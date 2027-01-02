#!/usr/bin/env python3
"""hackctl - closed-loop state machine for the ThinkPad T14p Gen 3 hackintosh bring-up.

The loop is deliberately boring: one attempt = one hypothesis = one change -> reboot -> objective
verifier -> promote to last-known-good (LKG) or roll back.  Every transition is written to
state/events.jsonl so an external agent or a human can audit what happened and why.

Exit codes:
  0  ok / PASS
  1  usage, state or IO error
  2  verifier verdict was FAIL (with --apply / verify)

Run `python hackctl.py --help` or `python hackctl.py <command> --help`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCHEMA = 1
GATE_ORDER = ["G0", "G1", "G2", "G3", "G4", "G5", "G6", "G7"]
GATE_STATUSES = ("pending", "in_progress", "passed", "blocked")
TERMINAL_ATTEMPT_STATUSES = ("promoted", "rolled_back", "cancelled")

REPO_ROOT = Path(__file__).resolve().parent


# --------------------------------------------------------------------------------------------- utils
class LoopError(Exception):
    pass


def now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def write_json(path: Path, data) -> None:
    """Atomic JSON write (safe across a crash or a reboot in the middle)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_json(path: Path, default=None):
    path = Path(path)
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise LoopError(f"cannot parse JSON {path}: {exc}") from exc


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


# --------------------------------------------------------------------------------------------- store
class Store:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.config_path = self.root / "config" / "loop.json"
        self.state_dir = self.root / "state"
        self.state_path = self.state_dir / "state.json"
        self.pending_path = self.state_dir / "pending.json"
        self.rollback_path = self.state_dir / "rollback-request.json"
        self.events_path = self.state_dir / "events.jsonl"
        self.attempts_dir = self.state_dir / "attempts"
        self.lkg_dir = self.state_dir / "lkg"
        self.reports_dir = self.state_dir / "reports"
        self.manual_dir = self.state_dir / "manual"

    # -- config / state
    def load_config(self) -> dict:
        cfg = read_json(self.config_path)
        if not cfg:
            raise LoopError(f"missing config: {self.config_path}")
        for key in ("device", "gates", "artifacts"):
            if key not in cfg:
                raise LoopError(f"config/loop.json is missing required key: {key}")
        return cfg

    def load_state(self, must_exist: bool = True) -> dict:
        state = read_json(self.state_path)
        if state is None:
            if must_exist:
                raise LoopError("state not initialized; run `python hackctl.py init` first")
            return self.fresh_state(self.load_config())
        if state.get("schema") != SCHEMA:
            raise LoopError(f"unsupported state schema {state.get('schema')}; expected {SCHEMA}")
        return state

    def fresh_state(self, cfg: dict) -> dict:
        gates = {g: "pending" for g in cfg["gates"]}
        if gates:
            gates[cfg["gates"][0]] = "in_progress"
        return {
            "schema": SCHEMA,
            "created_at": iso(now_utc()),
            "device": cfg.get("device", ""),
            "current_gate": cfg["gates"][0] if cfg["gates"] else "G0",
            "gates": gates,
            "active_attempt": None,
            "attempt_seq": 0,
            "current_lkg": None,
            "lkg": {},
            "manual": {},
        }

    def save_state(self, state: dict) -> None:
        write_json(self.state_path, state)

    # -- attempts
    def attempt_dir(self, attempt_id: str) -> Path:
        if not attempt_id.startswith('A-') or not attempt_id[2:].isascii() or not attempt_id[2:].isdigit():
            raise LoopError('invalid attempt id')
        return self.attempts_dir / attempt_id

    def attempt_path(self, attempt_id: str) -> Path:
        return self.attempt_dir(attempt_id) / "attempt.json"

    def load_attempt(self, attempt_id: str) -> dict:
        attempt = read_json(self.attempt_path(attempt_id))
        if not attempt:
            raise LoopError(f"attempt not found: {attempt_id}")
        return attempt

    def save_attempt(self, attempt: dict) -> None:
        attempt["updated_at"] = iso(now_utc())
        write_json(self.attempt_path(attempt["id"]), attempt)

    def list_attempts(self) -> list[dict]:
        if not self.attempts_dir.exists():
            return []
        out = []
        for p in sorted(self.attempts_dir.glob("A-*/attempt.json")):
            try:
                out.append(json.loads(p.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                continue
        return out

    # -- pending / rollback requests (consumed by the macOS agent)
    def write_pending(self, pending: dict) -> None:
        write_json(self.pending_path, pending)

    def read_pending(self):
        return read_json(self.pending_path)

    def clear_pending(self) -> None:
        try:
            self.pending_path.unlink()
        except FileNotFoundError:
            pass

    def write_rollback_request(self, request: dict) -> None:
        write_json(self.rollback_path, request)

    # -- events
    def event(self, kind: str, **fields) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        record = {"ts": iso(now_utc()), "event": kind}
        for k, v in fields.items():
            if v is not None:
                record[k] = v
        with open(self.events_path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def resolve_root(args) -> Path:
    root = getattr(args, "root", None) or os.environ.get("T14P_LOOP_ROOT") or str(REPO_ROOT)
    return Path(root).resolve()


def _import_verifier():
    tools = str(Path(__file__).resolve().parent / "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import verify  # noqa: WPS433 (lazy import keeps hackctl usable without verify for pure state ops)

    return verify


# --------------------------------------------------------------------------------------------- commands
def cmd_init(store: Store, args) -> int:
    cfg = store.load_config()
    if store.state_path.exists() and not args.force:
        print(f"already initialized: {store.state_path} (use --force to reset state)")
        return 0
    for d in (store.state_dir, store.attempts_dir, store.lkg_dir, store.reports_dir, store.manual_dir):
        d.mkdir(parents=True, exist_ok=True)
    state = store.fresh_state(cfg)
    store.save_state(state)
    store.event("init", gate=state["current_gate"], device=cfg.get("device"))
    print(f"initialized loop state at {store.state_path}")
    print(f"current gate: {state['current_gate']} ({state['gates'][state['current_gate']]})")
    return 0


def cmd_status(store: Store, args) -> int:
    cfg = store.load_config()
    state = store.load_state()
    pending = store.read_pending()
    attempts = store.list_attempts()
    active = state.get("active_attempt")
    active_attempt = read_json(store.attempt_path(active)) if active else None
    if args.json:
        print(json.dumps({
            "device": cfg.get("device"),
            "current_gate": state.get("current_gate"),
            "gates": state.get("gates"),
            "active_attempt": active_attempt,
            "pending": pending,
            "current_lkg": state.get("current_lkg"),
            "lkg": {g: {k: v for k, v in info.items() if k != "files"} for g, info in state.get("lkg", {}).items()},
            "attempts_total": len(attempts),
            "attempts_ok": sum(1 for a in attempts if a.get("status") == "verified" or a.get("status") == "promoted"),
            "boot_budget": cfg.get("boot_budget"),
        }, ensure_ascii=False, indent=2))
        return 0

    titles = cfg.get("gate_titles", {})
    print(f"device : {cfg.get('device')}")
    print(f"target : {cfg.get('target_os', '')}")
    print()
    print(f"{'gate':4s} {'status':12s} title")
    for g in cfg["gates"]:
        print(f"{g:4s} {state['gates'].get(g, '?'):12s} {titles.get(g, '')}")
    print()
    if active_attempt:
        print(f"active attempt: {active_attempt['id']} [{active_attempt['gate']}/{active_attempt['status']}]")
        print(f"  hypothesis  : {active_attempt.get('hypothesis', '')}")
        print(f"  change      : {active_attempt.get('change', '')}")
    else:
        print("active attempt: none")
    if pending:
        print(f"pending boot  : {pending.get('attempt')} gate={pending.get('gate')} expires={pending.get('expires_at')}")
    else:
        print("pending boot  : none")
    passed = [g for g in cfg["gates"] if state["gates"].get(g) == "passed"]
    lkg = state.get("lkg") or {}
    if lkg:
        print("last-known-good:")
        for g in cfg["gates"]:
            if g in lkg:
                info = lkg[g]
                print(f"  {g}: attempt {info.get('attempt')} at {info.get('promoted_at')} ({len(info.get('files', []))} files)")
    else:
        print("last-known-good: none")
    print(f"gates passed  : {', '.join(passed) if passed else 'none'}")
    print(f"attempts used : {len(attempts)} / {cfg.get('boot_budget', '?')} boot budget")
    return 0


def cmd_gate_set(store: Store, args) -> int:
    cfg = store.load_config()
    state = store.load_state()
    gate = args.gate.upper()
    if gate not in cfg["gates"]:
        raise LoopError(f"unknown gate {gate}; valid: {', '.join(cfg['gates'])}")
    if args.status not in GATE_STATUSES:
        raise LoopError(f"unknown gate status {args.status}; valid: {', '.join(GATE_STATUSES)}")
    old = state["gates"].get(gate)
    state["gates"][gate] = args.status
    if args.status == "in_progress":
        state["current_gate"] = gate
    store.save_state(state)
    store.event("gate_set", gate=gate, old=old, new=args.status, note=args.note)
    print(f"gate {gate}: {old} -> {args.status}")
    if args.status == "passed" and gate not in (state.get("lkg") or {}):
        print("warning: gate marked passed without an LKG snapshot; prefer `hackctl promote` so rollback has a target")
    return 0


def cmd_gate_list(store: Store, args) -> int:
    cfg = store.load_config()
    state = store.load_state()
    for g in cfg["gates"]:
        print(f"{g}\t{state['gates'].get(g)}\t{cfg.get('gate_titles', {}).get(g, '')}")
    return 0


def cmd_attempt_new(store: Store, args) -> int:
    cfg = store.load_config()
    state = store.load_state()
    gate = args.gate.upper()
    if gate not in cfg["gates"]:
        raise LoopError(f"unknown gate {gate}; valid: {', '.join(cfg['gates'])}")
    active = state.get("active_attempt")
    if active:
        raise LoopError(
            f"attempt {active} is still active; resolve it first "
            f"(`hackctl promote`, `hackctl rollback`, or `hackctl attempt cancel`)"
        )
    if not args.hypothesis.strip():
        raise LoopError("--hypothesis must not be empty")
    if not args.change.strip():
        raise LoopError("--change must not be empty (one attempt = one variable)")

    state["attempt_seq"] = int(state.get("attempt_seq", 0)) + 1
    attempt_id = f"A-{state['attempt_seq']:04d}"
    # init --force 会保留历史文件，不能从 A-0001 开始覆盖既有实验。
    while store.attempt_dir(attempt_id).exists():
        state['attempt_seq'] += 1
        attempt_id = f"A-{state['attempt_seq']:04d}"
    created = now_utc()
    ttl = args.ttl_hours if args.ttl_hours is not None else cfg.get("default_ttl_hours", 168)
    expires = created + timedelta(hours=ttl)
    rollback = args.rollback or "Restore the gate's last-known-good snapshot (hackctl rollback) and reboot."

    attempt = {
        "schema": SCHEMA,
        "id": attempt_id,
        "gate": gate,
        "status": "awaiting_boot",
        "created_at": iso(created),
        "updated_at": iso(created),
        "expires_at": iso(expires),
        "hypothesis": args.hypothesis.strip(),
        "change": args.change.strip(),
        "expected": list(args.expect or []),
        "rollback": rollback,
        "reports": [],
        "verdict": None,
        "verification": None,
        "notes": [],
    }
    pending = {
        "schema": SCHEMA,
        "attempt": attempt_id,
        "gate": gate,
        "created_at": iso(created),
        "expires_at": iso(expires),
        "hypothesis": attempt["hypothesis"],
        "change": attempt["change"],
        "expected_checks": attempt["expected"],
        "rollback": rollback,
        "max_rollbacks": int(cfg.get("max_rollbacks_per_attempt", 1)),
    }
    store.attempt_dir(attempt_id).mkdir(parents=True, exist_ok=True)
    store.save_attempt(attempt)
    store.write_pending(pending)
    state["active_attempt"] = attempt_id
    if state["gates"].get(gate) != "passed":
        state["gates"][gate] = "in_progress"
    state["current_gate"] = gate
    store.save_state(state)
    store.event("attempt_new", gate=gate, attempt=attempt_id, hypothesis=attempt["hypothesis"], change=attempt["change"])
    print(f"created {attempt_id} (gate {gate}) — awaiting reboot")
    print(f"pending file: {store.pending_path}")
    print(f"expires     : {attempt['expires_at']}")
    return 0


def cmd_attempt_list(store: Store, args) -> int:
    attempts = store.list_attempts()
    if not attempts:
        print("no attempts yet")
        return 0
    limit = args.limit if args.limit else len(attempts)
    print(f"{'id':8s} {'gate':4s} {'status':13s} {'verdict':7s} created  hypothesis")
    for a in attempts[-limit:]:
        print(f"{a['id']:8s} {a.get('gate', '?'):4s} {a.get('status', '?'):13s} "
              f"{str(a.get('verdict') or '-'):7s} {a.get('created_at', '')}  {a.get('hypothesis', '')[:80]}")
    return 0


def cmd_attempt_show(store: Store, args) -> int:
    state = store.load_state()
    attempt_id = args.attempt or state.get("active_attempt")
    if not attempt_id:
        if not args.attempt and not store.attempts_dir.exists():
            print("no attempts yet")
            return 0
        raise LoopError("no active attempt; pass an attempt id")
    attempt = store.load_attempt(attempt_id)
    print(json.dumps(attempt, ensure_ascii=False, indent=2))
    return 0


def _clear_active(store: Store, state: dict, attempt_id: str) -> None:
    if state.get("active_attempt") == attempt_id:
        state["active_attempt"] = None
    pending = store.read_pending()
    if pending and pending.get("attempt") == attempt_id:
        store.clear_pending()


def _apply_report(store: Store, state: dict, attempt: dict, report: dict, report_path: Path | None = None) -> str:
    if report.get("schema") != 1:
        raise LoopError(f"unsupported report schema: {report.get('schema')!r}")
    if report.get("gate") != attempt["gate"]:
        raise LoopError(f"report gate {report.get('gate')!r} does not match attempt gate {attempt['gate']!r}")
    verdict = report.get("verdict")
    if verdict not in ("PASS", "FAIL"):
        raise LoopError(f"report verdict must be PASS or FAIL, got {verdict!r}")
    if attempt.get("status") in TERMINAL_ATTEMPT_STATUSES:
        raise LoopError(f"attempt {attempt['id']} is already {attempt['status']}; cannot apply a verdict")

    if state.get('active_attempt') != attempt['id'] or report.get('attempt') != attempt['id']:
        raise LoopError('report does not match active attempt; run hackctl verify for this attempt')
    try:
        at = parse_iso(report.get('generated_at'))
    except (ValueError, TypeError) as exc:
        raise LoopError('invalid report timestamp') from exc
    if not parse_iso(attempt['created_at']) <= at <= min(parse_iso(attempt['expires_at']), now_utc()):
        raise LoopError('report outside attempt time window')
    if verdict == 'PASS':
        # 仅信任本地定义的必检项，不能让空报告、历史报告或降级 required 标志晋升。
        verify = _import_verifier()
        required = {s.id for s in verify._gate_specs(attempt['gate']) if s.required}
        checks = report.get('checks')
        if not isinstance(checks, list) or not all(isinstance(c, dict) for c in checks):
            raise LoopError('invalid checks in PASS report')
        automatic = {s.id for s in verify._gate_specs(attempt['gate']) if s.required and not s.manual}
        if any(c.get('manual') and c.get('id') in automatic for c in checks):
            raise LoopError('必需的自动检测不能用人工 PASS 替代')
        passed = {c.get('id') for c in checks if c.get('status') == 'pass' and c.get('required') is True}
        if (report.get('blocking_failures') != [] or passed != required
                or len({c.get('id') for c in checks}) != len(checks)
                or any(c.get('required') and c.get('status') != 'pass' for c in checks)):
            raise LoopError('incomplete or inconsistent PASS report')
        if attempt['gate'] != 'G0' and report.get('host', {}).get('platform') != 'Darwin':
            raise LoopError('macOS report required')

    # 跨系统同步后绝对路径不再有效，保存独立的已采纳报告并记录摘要。
    accepted = store.attempt_dir(attempt['id']) / 'accepted.json'
    write_json(accepted, report)
    attempt['accepted_sha256'] = sha256_file(accepted)
    attempt.setdefault("reports", []).append({
        "path": str(report_path) if report_path else None,
        "generated_at": report.get("generated_at"),
        "verdict": verdict,
        "counts": report.get("counts"),
        "blocking_failures": report.get("blocking_failures", []),
        "applied_at": iso(now_utc()),
    })
    attempt["verdict"] = verdict
    attempt["verification"] = {
        "verdict": verdict,
        "counts": report.get("counts"),
        "blocking_failures": report.get("blocking_failures", []),
        "generated_at": report.get("generated_at"),
        "report_path": str(report_path) if report_path else None,
    }
    attempt["status"] = "verified" if verdict == "PASS" else "failed"
    store.save_attempt(attempt)
    store.event("verdict", gate=attempt["gate"], attempt=attempt["id"], verdict=verdict,
                failures=report.get("blocking_failures", []))
    return verdict


def cmd_attempt_verdict(store: Store, args) -> int:
    state = store.load_state()
    attempt_id = args.attempt or state.get("active_attempt")
    if not attempt_id:
        raise LoopError("no active attempt; pass --attempt")
    attempt = store.load_attempt(attempt_id)
    report_path = Path(args.report)
    if not report_path.is_absolute():
        report_path = Path.cwd() / report_path
    report = read_json(report_path)
    if report is None:
        raise LoopError(f"report not found: {report_path}")
    verdict = _apply_report(store, state, attempt, report, report_path)
    counts = report.get("counts", {})
    print(f"{attempt['id']}: verdict {verdict} (pass={counts.get('pass', 0)} fail={counts.get('fail', 0)} skip={counts.get('skip', 0)})")
    if verdict == "PASS":
        print(f"next: `python hackctl.py promote --attempt {attempt['id']}` if you accept this as LKG")
    else:
        for check_id in report.get("blocking_failures", []):
            print(f"  blocking: {check_id}")
        print(f"next: `python hackctl.py rollback --attempt {attempt['id']} --note \"...\"`")
    return 0 if verdict == "PASS" else 2


def cmd_attempt_cancel(store: Store, args) -> int:
    state = store.load_state()
    attempt_id = args.attempt or state.get("active_attempt")
    if not attempt_id:
        raise LoopError("no active attempt to cancel")
    attempt = store.load_attempt(attempt_id)
    if attempt.get("status") in TERMINAL_ATTEMPT_STATUSES:
        raise LoopError(f"attempt {attempt_id} is already {attempt['status']}")
    attempt["status"] = "cancelled"
    attempt.setdefault("notes", []).append({"ts": iso(now_utc()), "note": args.note or "cancelled"})
    store.save_attempt(attempt)
    _clear_active(store, state, attempt_id)
    store.save_state(state)
    store.event("attempt_cancelled", gate=attempt["gate"], attempt=attempt_id, note=args.note)
    print(f"{attempt_id}: cancelled")
    return 0


def _collect_artifacts(store: Store, cfg: dict, gate: str, attempt_id: str):
    manifest_files, missing_patterns, copied = [], [], []
    dest_root = store.lkg_dir / gate / attempt_id
    files_root = dest_root / "files"
    if dest_root.exists():
        raise LoopError(f'保留已存在的快照目录，请核对后重试：{dest_root}')
    files_root.mkdir(parents=True, exist_ok=False)
    patterns = cfg.get("artifacts", {}).get(gate, [])
    seen = set()
    for pattern in patterns:
        # Python 3.12 及更早版本的末尾 ** 只匹配目录；补上文件通配符以兼容 macOS。
        glob = pattern + '/*' if pattern.endswith('/**') else pattern
        base = store.root / pattern[:-3] if pattern.endswith('/**') else store.state_dir
        matches = sorted(p for p in store.root.glob(glob) if p.is_file())
        if not matches:
            missing_patterns.append(pattern)
            continue
        for src in matches:
            if src.is_symlink() or not _is_within(src, base) or not _is_within(src, store.root):
                raise LoopError('拒绝归档链接或目录外产物')
            rel = src.relative_to(store.root)
            rel_posix = rel.as_posix()
            if rel_posix in seen:
                continue  # overlapping globs must not duplicate or overwrite
            seen.add(rel_posix)
            dst = files_root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            digest = sha256_file(dst)
            manifest_files.append({"path": rel_posix, "sha256": digest, "size": dst.stat().st_size})
            copied.append(rel_posix)
    return dest_root, files_root, manifest_files, missing_patterns, copied


def cmd_promote(store: Store, args) -> int:
    cfg = store.load_config()
    state = store.load_state()
    attempt_id = args.attempt or state.get("active_attempt")
    if not attempt_id:
        raise LoopError("no active attempt; pass --attempt")
    attempt = store.load_attempt(attempt_id)
    if (state.get('active_attempt') != attempt_id or attempt.get('status') != 'verified'
            or attempt.get('verdict') != 'PASS'):
        raise LoopError(f'attempt {attempt_id} is not verified PASS or no longer active')
    accepted = store.attempt_dir(attempt_id) / 'accepted.json'
    if not accepted.is_file() or sha256_file(accepted) != attempt.get('accepted_sha256'):
        raise LoopError('accepted report missing or changed; verify again')
    gate = attempt["gate"]
    if gate == 'G0':
        # 即使导入了外部报告也要复查真正会归档的本地数据，不用手工覆盖替代原始采集。
        verify = _import_verifier()
        report = verify.run_gate(root=store.root, gate='G0')
        if report['verdict'] != 'PASS' or any(c['manual'] for c in report['checks'] if c['required']):
            raise LoopError('G0 local dump missing, changed or manually overridden')
        # 防止验收后换成另一份结构合法的宿主快照，或在两种来源间偷换。
        def host_hashes(result):
            return next(((c.get('evidence') or {}).get('hashes') for c in result['checks'] if c['id'] == 'g0.meta'), None)
        if host_hashes(read_json(accepted)) != host_hashes(report):
            raise LoopError('Windows G0 evidence changed; verify again')
        # 原仓库只替换 MADT；完整 DSDT 仅作为补丁匹配输入，旧 acpi-out 不参与晋升。
        if not host_hashes(report):
            raise LoopError('本机部署要求 Windows 物理采集和原项目固件比对通过')
    dest_root, files_root, manifest_files, missing, copied = _collect_artifacts(store, cfg, gate, attempt_id)
    if not manifest_files or (gate != 'G0' and not any(p.endswith('/EFI/OC/config.plist') for p in copied)):
        shutil.rmtree(dest_root, ignore_errors=True)
        raise LoopError(f'no artifacts matched for gate {gate} or EFI missing; promote on the Windows workspace after sync')

    promoted_at = iso(now_utc())
    manifest = {
        "schema": SCHEMA,
        "gate": gate,
        "attempt": attempt_id,
        "promoted_at": promoted_at,
        "patterns": cfg.get("artifacts", {}).get(gate, []),
        "files": manifest_files,
        "missing_patterns": missing,
    }
    write_json(dest_root / "manifest.json", manifest)
    write_json(store.lkg_dir / gate / "manifest.json", manifest)
    write_json(dest_root / "attempt.json", {"attempt": attempt, "source_report": attempt.get("verification")})

    previous = (state.get("lkg") or {}).get(gate)
    state.setdefault("lkg", {})[gate] = {
        "gate": gate,
        "attempt": attempt_id,
        "promoted_at": promoted_at,
        "entry": str(dest_root.relative_to(store.root).as_posix()),
        "files": manifest_files,
        "missing_patterns": missing,
    }
    state["current_lkg"] = gate
    state.setdefault("gates", {})[gate] = "passed"
    attempt["status"] = "promoted"
    attempt["promoted_at"] = promoted_at
    attempt["lkg_entry"] = state["lkg"][gate]["entry"]
    store.save_attempt(attempt)
    _clear_active(store, state, attempt_id)
    store.save_state(state)
    store.event("promote", gate=gate, attempt=attempt_id, files=len(manifest_files),
                previous_lkg=previous.get("attempt") if previous else None, missing_patterns=missing or None)
    print(f"promoted {gate} LKG <- {attempt_id}: {len(manifest_files)} artifact file(s) captured")
    for rel in copied[:12]:
        print(f"  + {rel}")
    if len(copied) > 12:
        print(f"  ... {len(copied) - 12} more")
    if missing:
        print("patterns with no match (recorded in manifest): " + ", ".join(missing))
    print(f"manifest: {dest_root / 'manifest.json'}")
    idx = cfg["gates"].index(gate)
    if idx + 1 < len(cfg["gates"]):
        nxt = cfg["gates"][idx + 1]
        print(f"next: `python hackctl.py gate set {nxt} in_progress`")
    return 0


def cmd_rollback(store: Store, args) -> int:
    cfg = store.load_config()
    state = store.load_state()
    attempt_id = args.attempt or state.get("active_attempt")
    if not attempt_id:
        raise LoopError("no active attempt; pass --attempt")
    attempt = store.load_attempt(attempt_id)
    gate = attempt["gate"]
    if attempt.get("status") == "promoted" and not args.force:
        raise LoopError(f"attempt {attempt_id} was promoted; refusing to roll back without --force")

    lkg = (state.get("lkg") or {}).get(gate)
    restored, skipped = [], []
    if args.restore_workspace:
        if not lkg:
            raise LoopError('no LKG for this gate; no workspace files restored')
        entry = store.lkg_dir / gate / lkg['attempt']
        manifest = read_json(entry / 'manifest.json') or {}
        if (not manifest.get('files') or manifest['files'] != lkg.get('files')
                or manifest.get('attempt') != lkg['attempt'] or manifest.get('gate') != gate):
            raise LoopError('missing or inconsistent LKG manifest')
        # 先验证整批快照，最后一份文件损坏时，也不应提前覆盖第一份工作文件。
        ready = []
        for item in manifest['files']:
            rel = item['path']
            src, dst = entry / 'files' / rel, store.root / rel
            if not _is_within(src, entry / 'files') or not src.is_file() or sha256_file(src) != item.get('sha256'):
                raise LoopError(f'LKG artifact hash mismatch or missing: {rel}; refusing to restore')
            if rel.startswith('state/'):
                skipped.append(rel + ' (state/ is not restored)')
                continue
            parts = Path(rel).parts
            if (len(parts) < 3 or parts[0] != 'dist' or '..' in parts or Path(rel).is_absolute()
                    or parts[1] not in ('EFI', 'EFI-setup', 'EFI-graphics', 'EFI-test')
                    or not _is_within(dst, store.root / 'dist' / parts[1]) or not _is_within(dst, store.root)):
                raise LoopError(f'outside candidate directory: {rel}')
            ready.append((src, dst, rel))
        for src, dst, rel in ready:
            dst.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=dst.parent, delete=False) as tmp:
                staged = Path(tmp.name)
            try:
                shutil.copy2(src, staged)
                os.replace(staged, dst)
            finally:
                staged.unlink(missing_ok=True)
            restored.append(rel)

    request = {
        "schema": SCHEMA,
        "attempt": attempt_id,
        "gate": gate,
        "reason": args.note or "rollback requested",
        "requested_at": iso(now_utc()),
        "lkg_attempt": lkg.get("attempt") if lkg else None,
        "workspace_restored": restored,
        "note": "macOS agent: reboot-detect.sh runs restore-lkg.sh if installed, then clears this file",
    }
    store.write_rollback_request(request)
    attempt["status"] = "rolled_back"
    attempt.setdefault("notes", []).append({
        "ts": iso(now_utc()),
        "note": args.note or "rolled back",
        "restored": restored,
        "lkg_attempt": lkg.get("attempt") if lkg else None,
    })
    store.save_attempt(attempt)
    _clear_active(store, state, attempt_id)
    store.save_state(state)
    store.event("rollback", gate=gate, attempt=attempt_id, lkg_attempt=lkg.get("attempt") if lkg else None,
                restored=restored or None, note=args.note)
    print(f"{attempt_id}: rolled back (gate {gate})")
    if lkg:
        print(f"LKG target: {lkg.get('attempt')} ({lkg.get('entry')})")
    else:
        print("warning: no LKG exists for this gate yet")
    if restored:
        print(f"restored {len(restored)} workspace file(s): " + ", ".join(restored[:8]) + (" ..." if len(restored) > 8 else ""))
    if skipped:
        print(f"skipped {len(skipped)} file(s): " + ", ".join(skipped[:5]) + (" ..." if len(skipped) > 5 else ""))
    print(f"rollback request written: {store.rollback_path}")
    return 0


def cmd_verify(store: Store, args) -> int:
    verify = _import_verifier()
    cfg = store.load_config()
    state = store.load_state()
    attempt = None
    attempt_id = args.attempt or state.get("active_attempt")
    if attempt_id:
        attempt = store.load_attempt(attempt_id)
    gate = (args.gate or (attempt["gate"] if attempt else state.get("current_gate"))).upper()
    if gate not in cfg["gates"]:
        raise LoopError(f"unknown gate {gate}")
    if args.gate and attempt and gate != attempt["gate"]:
        raise LoopError(f"--gate {gate} does not match active attempt {attempt['id']} gate {attempt['gate']}")

    dump_dir = Path(args.dump_dir).resolve() if args.dump_dir else None
    if attempt_id and attempt_id != state.get('active_attempt'):
        raise LoopError('refusing to overwrite a historical attempt report')
    if args.apply and not attempt:
        raise LoopError('--apply requires an active attempt')
    if args.apply and gate == 'G0' and dump_dir and dump_dir != (store.state_dir / 'g0').resolve():
        raise LoopError('copy the dump to state/g0 before --apply')
    report = verify.run_gate(root=store.root, gate=gate, dump_dir=dump_dir)
    report['attempt'] = attempt_id

    report_path = None
    if attempt is not None and attempt.get("gate") == gate:
        adir = store.attempt_dir(attempt["id"])
        adir.mkdir(parents=True, exist_ok=True)
        n = len(attempt.get("reports") or []) + 1
        report_path = adir / f"report-{n}.json"
        write_json(report_path, report)
        write_json(adir / "report-latest.json", report)
    else:
        stamp = now_utc().strftime("%Y%m%d-%H%M%S")
        report_path = store.reports_dir / f"{gate}-{stamp}.json"
        write_json(report_path, report)
    if args.out:
        write_json(Path(args.out).resolve(), report)
    store.reports_dir.mkdir(parents=True, exist_ok=True)
    write_json(store.reports_dir / f"latest-{gate}.json", report)

    verdict = report["verdict"]
    counts = report["counts"]
    print(f"{gate} verification: {verdict}  pass={counts['pass']} fail={counts['fail']} skip={counts['skip']}"
          + (f"  report={report_path}" if report_path else ""))
    for chk in report["checks"]:
        if chk["status"] != "pass" and (chk["required"] or args.verbose):
            print(f"  [{chk['status'].upper():4s}] {chk['id']}: {chk['detail']}")

    if args.apply:
        _apply_report(store, state, attempt, report, report_path)
        print(f"applied to {attempt['id']}: status={attempt['status']}")

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if verdict == "PASS" else 2


def cmd_manual_list(store: Store, args) -> int:
    verify = _import_verifier()
    for entry in verify.manual_checks():
        rec = read_json(store.manual_dir / f"{entry['id']}.json")
        status = rec.get("status") if rec else "unset"
        line = f"{entry['id']:28s} {entry['gate']:3s} required={str(entry['required']):5s} {status:5s}  {entry['title']}"
        print(line)
    return 0


def cmd_manual_set(store: Store, args) -> int:
    verify = _import_verifier()
    entry = verify.check_meta(args.check)
    if not entry:
        raise LoopError(f"unknown check: {args.check}; see `python tools/verify.py --list`")
    if args.status not in ("pass", "fail"):
        raise LoopError("--status must be pass or fail")
    at = iso(now_utc())
    rec = {"check": args.check, "gate": entry["gate"], "status": args.status, "note": args.note or "", "at": at}
    write_json(store.manual_dir / f"{args.check}.json", rec)
    state = store.load_state()
    state.setdefault("manual", {})[args.check] = {"status": args.status, "note": rec["note"], "at": at}
    store.save_state(state)
    store.event("manual", gate=entry["gate"], check=args.check, status=args.status, note=args.note)
    print(f"{args.check}: {args.status} recorded")
    return 0


def cmd_manual_clear(store: Store, args) -> int:
    verify = _import_verifier()
    entry = verify.check_meta(args.check)
    if not entry:
        raise LoopError(f"unknown check: {args.check}; see `python tools/verify.py --list`")
    try:
        (store.manual_dir / f"{args.check}.json").unlink()
    except FileNotFoundError:
        pass
    state = store.load_state()
    state.get("manual", {}).pop(args.check, None)
    store.save_state(state)
    print(f"{args.check}: cleared")
    return 0


def cmd_pending_show(store: Store, args) -> int:
    pending = store.read_pending()
    if not pending:
        print("no pending reboot")
        return 0
    print(json.dumps(pending, ensure_ascii=False, indent=2))
    return 0


def cmd_history(store: Store, args) -> int:
    if not store.events_path.exists():
        print("no events yet")
        return 0
    lines = store.events_path.read_text(encoding="utf-8").splitlines()
    lines = [ln for ln in lines if ln.strip()]
    if args.limit:
        lines = lines[-args.limit:]
    for ln in lines:
        try:
            rec = json.loads(ln)
        except json.JSONDecodeError:
            print(ln)
            continue
        bits = [rec.get("ts", ""), rec.get("event", "")]
        for key in ("gate", "attempt", "verdict", "status", "check", "note"):
            if rec.get(key):
                bits.append(f"{key}={rec[key]}")
        if rec.get("failures"):
            bits.append("failures=" + ",".join(rec["failures"]))
        print("  ".join(str(b) for b in bits))
    return 0


def cmd_doctor(store: Store, args) -> int:
    issues, notes = [], []
    try:
        cfg = store.load_config()
        notes.append(f"config ok: {cfg.get('device')}")
    except LoopError as exc:
        issues.append(str(exc))
        cfg = None
    try:
        state = store.load_state()
        notes.append(f"state ok: gate {state.get('current_gate')}, {len(store.list_attempts())} attempt(s)")
    except LoopError as exc:
        issues.append(str(exc))
    for rel in ('tools/build_efi.py', 'tools/sources.json', 'tools/preflight.py',
                't14p-dump/acpi/apic.dat', 't14p-dump/acpi/dsdt.dat', 'dist/EFI/OC/config.plist'):
        if (store.root / rel).exists():
            notes.append(f"payload ok: {rel}")
        else:
            notes.append(f"payload missing (optional until needed): {rel}")
    try:
        verify = _import_verifier()
        gates = verify.gate_summary()
        notes.append("verifier gates: " + ", ".join(f"{g}:{n} checks" for g, n in gates.items()))
    except Exception as exc:  # pragma: no cover - defensive doctor
        issues.append(f"verifier import failed: {exc}")
    for line in notes:
        print(f"OK   {line}")
    for line in issues:
        print(f"FAIL {line}")
    print("doctor:", "ok" if not issues else f"{len(issues)} issue(s)")
    return 0 if not issues else 1


# --------------------------------------------------------------------------------------------- CLI
def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", default=argparse.SUPPRESS, help="repo root (default: script dir or T14P_LOOP_ROOT)")

    p = argparse.ArgumentParser(prog="hackctl", description="Closed-loop state machine for the T14p Gen 3 hackintosh.")
    p.add_argument("--root", default=None, help="repo root (default: script dir or T14P_LOOP_ROOT)")
    sub = p.add_subparsers(dest="command", required=True)

    q = sub.add_parser("init", parents=[common], help="initialize state/")
    q.add_argument("--force", action="store_true", help="reset state.json (keeps attempts/LKG files on disk)")
    q.set_defaults(func=cmd_init)

    q = sub.add_parser("status", parents=[common], help="show gate board, active attempt, LKG")
    q.add_argument("--json", action="store_true")
    q.set_defaults(func=cmd_status)

    q = sub.add_parser("doctor", parents=[common], help="sanity-check config, state, verifier and payloads")
    q.set_defaults(func=cmd_doctor)

    g = sub.add_parser("gate", parents=[common], help="gate operations")
    gs = g.add_subparsers(dest="gate_cmd", required=True)
    q = gs.add_parser("list", parents=[common], help="list gates and status")
    q.set_defaults(func=cmd_gate_list)
    q = gs.add_parser("set", parents=[common], help="set gate status")
    q.add_argument("gate")
    q.add_argument("status", choices=GATE_STATUSES)
    q.add_argument("--note", default="")
    q.set_defaults(func=cmd_gate_set)

    a = sub.add_parser("attempt", parents=[common], help="attempt operations")
    asub = a.add_subparsers(dest="attempt_cmd", required=True)

    q = asub.add_parser("new", parents=[common], help="start one single-change attempt and arm pending.json")
    q.add_argument("--gate", required=True)
    q.add_argument("--hypothesis", required=True)
    q.add_argument("--change", required=True, help="exactly what single variable/file/boot-arg changes")
    q.add_argument("--expect", action="append", default=[], help="expected verifier outcome (repeatable)")
    q.add_argument("--rollback", default="", help="rollback plan for this attempt")
    q.add_argument("--ttl-hours", type=int, default=None)
    q.set_defaults(func=cmd_attempt_new)

    q = asub.add_parser("list", parents=[common], help="list attempts")
    q.add_argument("--limit", type=int, default=0)
    q.set_defaults(func=cmd_attempt_list)

    q = asub.add_parser("show", parents=[common], help="show one attempt (default: active)")
    q.add_argument("--attempt", default=None)
    q.set_defaults(func=cmd_attempt_show)

    q = asub.add_parser("verdict", parents=[common], help="record a verdict from a verifier report (objective only)")
    q.add_argument("--attempt", default=None)
    q.add_argument("--report", required=True)
    q.set_defaults(func=cmd_attempt_verdict)

    q = asub.add_parser("cancel", parents=[common], help="cancel the active attempt")
    q.add_argument("--attempt", default=None)
    q.add_argument("--note", default="")
    q.set_defaults(func=cmd_attempt_cancel)

    q = sub.add_parser("promote", parents=[common], help="promote a verified PASS attempt to LKG for its gate")
    q.add_argument("--attempt", default=None)
    q.set_defaults(func=cmd_promote)

    q = sub.add_parser("rollback", parents=[common], help="roll back an attempt, restore workspace LKG, write request")
    q.add_argument("--attempt", default=None)
    q.add_argument("--restore-workspace", action="store_true")
    q.add_argument("--force", action="store_true")
    q.add_argument("--note", default="")
    q.set_defaults(func=cmd_rollback)

    q = sub.add_parser("verify", parents=[common], help="run the objective verifier for a gate")
    q.add_argument("--gate", default=None)
    q.add_argument("--attempt", default=None)
    q.add_argument("--dump-dir", default=None, help="G0 dump directory (default: state/g0)")
    q.add_argument("--out", default=None, help="also write the report to this path")
    q.add_argument("--apply", action="store_true", help="attach the verdict to the active attempt")
    q.add_argument("--json", action="store_true", help="print the full report JSON after the summary")
    q.add_argument("--verbose", "-v", action="store_true", help="print passing/info checks too")
    q.set_defaults(func=cmd_verify)

    m = sub.add_parser("manual", parents=[common], help="record human-verified checks")
    msub = m.add_subparsers(dest="manual_cmd", required=True)
    q = msub.add_parser("list", parents=[common])
    q.set_defaults(func=cmd_manual_list)
    q = msub.add_parser("set", parents=[common])
    q.add_argument("check")
    q.add_argument("--status", required=True, choices=("pass", "fail"))
    q.add_argument("--note", default="")
    q.set_defaults(func=cmd_manual_set)
    q = msub.add_parser("clear", parents=[common])
    q.add_argument("check")
    q.set_defaults(func=cmd_manual_clear)

    q = sub.add_parser("pending", parents=[common], help="show pending reboot request")
    q.add_argument("pending_cmd", nargs="?", default="show", choices=("show",))
    q.set_defaults(func=cmd_pending_show)

    q = sub.add_parser("history", parents=[common], help="show append-only event log")
    q.add_argument("--limit", type=int, default=30)
    q.set_defaults(func=cmd_history)

    return p


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    store = Store(resolve_root(args))
    try:
        return int(args.func(store, args) or 0)
    except LoopError as exc:
        print(f"hackctl: error: {exc}", file=sys.stderr)
        return 1
    except FileNotFoundError as exc:
        print(f"hackctl: error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

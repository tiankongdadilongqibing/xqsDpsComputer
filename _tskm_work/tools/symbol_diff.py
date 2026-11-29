#!/usr/bin/env python3
"""
Post-update symbol signature verifier for TskAnalyzer (Evolution #5 from tsk_bepinex_architecture.md).
Checks every entry in hooks-manifest.json against an Assembly-CSharp.dll (using metascan.exe)
or against a pre-dumped metadata text file. Strictly ASCII stdout for GBK console safety.
"""

import argparse
import json
import os
import subprocess
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_MANIFEST = os.path.join(SCRIPT_DIR, "hooks-manifest.json")
DEFAULT_METASCAN_EXE = os.environ.get(
    "TSK_METASCAN_EXE",
    r"D:\dmmplayer\dev\metascan\bin\Release\net6.0\metascan.exe",
)


def normalize_type(t: str) -> str:
    return (
        t.replace("Il2CppSystem.Collections.Generic.", "System.Collections.Generic.")
        .replace("/", "+")
        .strip()
    )


def resolve_metascan_exe(cli_path: str = "") -> str:
    candidates = [
        cli_path,
        os.environ.get("TSK_METASCAN_EXE", ""),
        os.path.join(SCRIPT_DIR, "metascan.exe"),
        DEFAULT_METASCAN_EXE,
    ]
    for cand in candidates:
        if cand and os.path.exists(cand):
            return cand
    return cli_path or DEFAULT_METASCAN_EXE


def inspect_dll_type(dll_path: str, type_name: str, metascan_exe: str = "") -> list[str]:
    exe = resolve_metascan_exe(metascan_exe)
    if not os.path.exists(exe):
        raise FileNotFoundError(
            f"metascan.exe not found at {exe}; set TSK_METASCAN_EXE, pass --metascan-exe, or use --dump"
        )
    p = subprocess.run(
        [exe, dll_path, "type", type_name],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if p.returncode != 0:
        return []
    return [line.strip() for line in p.stdout.splitlines() if line.strip().startswith("M ")]


def inspect_dump_text(dump_path: str) -> dict[str, list[str]]:
    by_type: dict[str, list[str]] = {}
    cur = None
    with open(dump_path, "r", encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("== [Assembly-CSharp.dll] "):
                parts = line[len("== [Assembly-CSharp.dll] "):].strip().split(" ")
                cur = parts[1] if len(parts) > 1 else parts[0]
                by_type[cur] = []
            elif cur and line.startswith("  M "):
                by_type[cur].append(line.strip())
    return by_type


def method_matches(lines: list[str], method: str, params: list[str]) -> bool:
    norm_params = [normalize_type(p) for p in params]
    for line in lines:
        # Format from TskDumper:  M [static ]RetType Method(Type p1, Type p2)
        # Format from metascan:   M Method(Type p1, Type p2) : RetType
        idx = line.find(f"{method}(")
        if idx < 0:
            continue
        # Ensure boundary before method name
        if idx > 0 and line[idx - 1] not in (" ", "\t"):
            continue
        paren_open = idx + len(method)
        paren_close = line.find(")", paren_open)
        if paren_close < 0:
            continue
        inner = line[paren_open + 1 : paren_close].strip()
        if not inner:
            actual_types = []
        else:
            # Split top-level commas (respecting generics <...>)
            parts = []
            depth = 0
            cur = []
            for ch in inner:
                if ch == "<":
                    depth += 1
                elif ch == ">":
                    depth -= 1
                elif ch == "," and depth == 0:
                    parts.append("".join(cur).strip())
                    cur = []
                    continue
                cur.append(ch)
            if cur:
                parts.append("".join(cur).strip())
            actual_types = []
            for part in parts:
                # Strip parameter name and default value (= ...)
                p_clean = part.split("=")[0].strip()
                # Last space separates type and param name
                tokens = p_clean.rsplit(" ", 1)
                t_str = tokens[0].strip()
                if t_str.startswith("out ") or t_str.startswith("ref "):
                    t_str = t_str[4:].strip()
                actual_types.append(normalize_type(t_str))
        if actual_types == norm_params:
            return True
    return False


def verify_manifest(
    manifest: dict,
    dll_path: str,
    dump_map: dict[str, list[str]] | None,
    verbose: bool = True,
    metascan_exe: str = "",
) -> tuple[int, int]:
    ok = 0
    missing = 0
    cache: dict[str, list[str]] = {}

    for h in manifest.get("hooks", []):
        label = h["label"]
        tname = h["type"]
        mname = h["method"]
        params = h.get("params", [])

        if dump_map is not None:
            lines = dump_map.get(tname, [])
        else:
            if tname not in cache:
                cache[tname] = inspect_dll_type(dll_path, tname, metascan_exe=metascan_exe)
            lines = cache[tname]

        if method_matches(lines, mname, params):
            if verbose:
                print(f"[OK]      {label}")
            ok += 1
        else:
            if verbose:
                print(f"[MISSING] {label}")
            missing += 1
    return ok, missing


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify TskAnalyzer hook signatures against Assembly-CSharp")
    ap.add_argument("--manifest", default=DEFAULT_MANIFEST)
    ap.add_argument("--dll", default="", help="Path to Assembly-CSharp.dll (interop)")
    ap.add_argument("--dump", default="", help="Path to TskDumper text dump")
    ap.add_argument(
        "--metascan-exe",
        default="",
        help="Path to metascan.exe (overrides TSK_METASCAN_EXE env var)",
    )
    ap.add_argument("--selftest", action="store_true", help="Tamper one manifest param type in memory and assert failure")
    args = ap.parse_args()

    with open(args.manifest, "r", encoding="utf-8") as fh:
        manifest = json.load(fh)

    dump_map = None
    dll_path = args.dll
    if args.dump:
        dump_map = inspect_dump_text(args.dump)
    elif not dll_path:
        # Auto-detect BepInEx/interop or ref-interop
        work = os.path.dirname(SCRIPT_DIR)
        root = os.path.dirname(work)
        for cand in [
            os.path.join(root, "BepInEx", "interop", "Assembly-CSharp.dll"),
            os.path.join(work, "ref-interop", "Assembly-CSharp.dll"),
        ]:
            if os.path.exists(cand):
                dll_path = cand
                break

    if not dump_map and (not dll_path or not os.path.exists(dll_path)):
        print("[ERR] specify --dll <Assembly-CSharp.dll> or --dump <tsk_assembly_csharp.txt>")
        return 2

    ok, missing = verify_manifest(
        manifest, dll_path, dump_map, verbose=not args.selftest, metascan_exe=args.metascan_exe
    )
    if args.selftest:
        if missing != 0 or ok == 0:
            print(f"[FAIL] selftest baseline failed: ok={ok} missing={missing}")
            return 1
        tampered = json.loads(json.dumps(manifest))
        target_hook = next((h for h in tampered.get("hooks", []) if h.get("params")), None)
        if target_hook is None:
            print("[FAIL] selftest: no hook with params found in manifest")
            return 1
        target_hook["params"][0] = "System.TamperedType"
        ok2, missing2 = verify_manifest(
            tampered, dll_path, dump_map, verbose=False, metascan_exe=args.metascan_exe
        )
        if missing2 < 1:
            print(f"[FAIL] selftest: tampered param type was NOT detected (ok={ok2} missing={missing2})")
            return 1
        print(f"[PASS] SYMBOL_DIFF_SELFTEST: baseline={ok}/{ok} tampered_detected={missing2} ({target_hook['label']})")
        return 0

    print(f"SYMBOL_DIFF: ok={ok} missing={missing} total={ok + missing}")
    return 0 if missing == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

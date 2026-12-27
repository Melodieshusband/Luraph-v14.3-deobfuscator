import json
import re
import sys

UNCOND_JUMP_FIELD = {
    119: "E",
    53: "lp",
    83: "lp",
}

COND_JUMP_FIELD = {
    2: "E",
    12: "S",
    26: "lp",
    27: "E",
    28: "S",
    29: "E",
    30: "S",
    39: "S",
    57: "S",
    73: "E",
    82: "lp",
    89: "S",
    94: "E",
    98: "S",
    99: "E",
    103: "lp",
}

RETURN_OPS = {19, 35, 38, 46, 70, 77, 87, 96}

LUAU_KEYWORDS = {
    "and", "break", "do", "else", "elseif", "end", "false", "for",
    "function", "if", "in", "local", "nil", "not", "or", "repeat",
    "return", "then", "true", "until", "while", "continue",
}

IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def is_ident(s):
    return isinstance(s, str) and bool(IDENT_RE.match(s)) and s not in LUAU_KEYWORDS


def fmt_str(v):
    out = ['"']
    for b in v.encode("utf-8"):
        if b == 92:
            out.append("\\\\")
        elif b == 34:
            out.append('\\"')
        elif b == 10:
            out.append("\\n")
        elif b == 13:
            out.append("\\r")
        elif b == 9:
            out.append("\\t")
        elif b < 32 or b >= 127:
            out.append(f"\\{b:03d}")
        else:
            out.append(chr(b))
    out.append('"')
    return "".join(out)


def fmt_const(v):
    if v is None:
        return "nil"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return fmt_str(v)
    return "nil"


def patch_proto(p):
    ops = list(p["opcodes"])
    E = list(p["E"])
    S = list(p["S"])
    lp = list(p["lp"])
    l = p["l"]
    G = p["G"]
    Hp = p["Hp"]
    n = len(ops)

    stub_indices = set()
    reg_table = {}
    regs = {}

    for _ in range(5):
        reg_table.clear()
        regs.clear()
        for i in range(n):
            op = ops[i]
            if op in (101, 69):
                reg_table[lp[i]] = "w"
                stub_indices.add(i)
            elif op == 117:
                reg_table[lp[i]] = "E"
                stub_indices.add(i)
            elif op == 115:
                reg_table[E[i]] = "S"
                stub_indices.add(i)
            elif op == 8:
                reg_table[lp[i]] = "lp"
                stub_indices.add(i)
            elif op == 75:
                if E[i] in reg_table:
                    reg_table[lp[i]] = reg_table[E[i]]
                elif lp[i] == E[i]:
                    stub_indices.add(i)
            elif op == 90 and E[i] in reg_table:
                reg_table.pop(E[i], None)
                stub_indices.add(i)
            elif op == 25 and isinstance(l[i], (int, float)):
                regs[lp[i]] = l[i]
            elif op == 37 and E[i] in regs and isinstance(G[i], (int, float)):
                regs[lp[i]] = regs[E[i]] + G[i]
            elif op == 97 and S[i] in reg_table and isinstance(l[i], int) and isinstance(Hp[i], int):
                idx = l[i] - 1
                if 0 <= idx < n:
                    tbl = reg_table[S[i]]
                    if tbl == "w" and 0 <= Hp[i] <= 121:
                        ops[idx] = Hp[i]
                    elif tbl == "E":
                        E[idx] = Hp[i]
                    elif tbl == "S":
                        S[idx] = Hp[i]
                    elif tbl == "lp":
                        lp[idx] = Hp[i]
                stub_indices.add(i)
            elif op == 74 and lp[i] in reg_table and E[i] in regs and isinstance(G[i], int):
                idx = G[i] - 1
                val = int(regs[E[i]])
                if 0 <= idx < n:
                    tbl = reg_table[lp[i]]
                    if tbl == "w" and 0 <= val <= 121:
                        ops[idx] = val
                    elif tbl == "E":
                        E[idx] = val
                    elif tbl == "S":
                        S[idx] = val
                    elif tbl == "lp":
                        lp[idx] = val
                stub_indices.add(i)
            elif op == 121:
                stub_indices.add(i)

    p["opcodes"] = ops
    p["E"] = E
    p["S"] = S
    p["lp"] = lp
    p["stub_indices"] = stub_indices
    return p


def build_blocks(p):
    ops = p["opcodes"]
    n = len(ops)
    leaders = {0}
    for i, op in enumerate(ops):
        field = UNCOND_JUMP_FIELD.get(op) or COND_JUMP_FIELD.get(op)
        if field:
            target = p[field][i]
            if isinstance(target, int) and 0 <= target < n:
                leaders.add(target)
            if i + 1 < n:
                leaders.add(i + 1)
        elif op in RETURN_OPS:
            if i + 1 < n:
                leaders.add(i + 1)
    sorted_leaders = sorted(leaders)
    blocks = []
    for idx, start in enumerate(sorted_leaders):
        end = sorted_leaders[idx + 1] if idx + 1 < len(sorted_leaders) else n
        blocks.append({"start": start, "end": end})
    return blocks


def block_at(blocks, idx):
    for bi, b in enumerate(blocks):
        if b["start"] <= idx < b["end"]:
            return bi
    return -1


def build_cfg(p, blocks):
    ops = p["opcodes"]
    edges = {i: [] for i in range(len(blocks))}
    for bi, b in enumerate(blocks):
        last = b["end"] - 1
        if last < 0 or last >= len(ops):
            continue
        op = ops[last]
        if op in UNCOND_JUMP_FIELD:
            t = p[UNCOND_JUMP_FIELD[op]][last]
            tb = block_at(blocks, t) if isinstance(t, int) else -1
            if tb != -1:
                edges[bi].append(("jmp", tb))
        elif op in COND_JUMP_FIELD:
            t = p[COND_JUMP_FIELD[op]][last]
            tb = block_at(blocks, t) if isinstance(t, int) else -1
            if tb != -1:
                edges[bi].append(("true", tb))
            if bi + 1 < len(blocks):
                edges[bi].append(("false", bi + 1))
        elif op in RETURN_OPS:
            pass
        else:
            if bi + 1 < len(blocks):
                edges[bi].append(("fall", bi + 1))
    return edges


def compute_dom(nodes, preds, entry):
    dom = {b: set(nodes) for b in nodes}
    dom[entry] = {entry}
    changed = True
    while changed:
        changed = False
        for b in nodes:
            if b == entry:
                continue
            ps = [p for p in preds[b] if p in nodes]
            if not ps:
                continue
            nd = set.intersection(*(dom[p] for p in ps)) | {b}
            if nd != dom[b]:
                dom[b] = nd
                changed = True
    return dom


def resolve_upvals(ps):
    upval_names = {0: {}}
    captured_regs = {i: set() for i in range(len(ps))}
    queue = [0]
    seen = {0}
    while queue:
        pid = queue.pop(0)
        p = ps[pid]
        parent_uv = upval_names[pid]
        for i, op in enumerate(p["opcodes"]):
            if op == 79 and isinstance(p["Hp"][i], dict) and "__proto__" in p["Hp"][i]:
                cid = p["Hp"][i]["__proto__"]
                if cid not in seen:
                    seen.add(cid)
                    queue.append(cid)
                uv_map = {}
                uv_raw = ps[cid].get("upvals") or {}
                if isinstance(uv_raw, dict):
                    for k_str, item in uv_raw.items():
                        idx = int(k_str) - 1
                        reg = item.get("2", 0)
                        kind = item.get("3", 0)
                        if kind in (0, 1):
                            captured_regs[pid].add(reg)
                            uv_map[idx] = f"u_{pid}_{reg}"
                        else:
                            uv_map[idx] = parent_uv.get(reg, f"u_{pid}_{reg}")
                upval_names[cid] = uv_map
    return upval_names, captured_regs


def lift_proto_full(ps, pid, upval_names, captured_regs, indent_level=0):
    p = ps[pid]
    blocks = build_blocks(p)
    edges = build_cfg(p, blocks)

    vis = {0}
    st = [0]
    while st:
        u = st.pop()
        for _, v in edges.get(u, []):
            if v not in vis:
                vis.add(v)
                st.append(v)

    nodes = sorted(vis)
    preds = {b: [] for b in nodes}
    for u in nodes:
        for _, v in edges.get(u, []):
            if v in preds:
                preds[v].append(u)

    while True:
        merged = False
        for u in list(nodes):
            if u not in nodes:
                continue
            es = edges.get(u, [])
            if len(es) == 1 and es[0][0] in ("jmp", "fall"):
                v = es[0][1]
                if v != u and v in nodes and len(preds.get(v, [])) == 1 and v != 0:
                    b_u = blocks[u]
                    b_v = blocks[v]
                    if "chain" not in b_u:
                        b_u["chain"] = [u]
                    b_u["chain"].extend(b_v.get("chain", [v]))
                    edges[u] = edges.get(v, [])
                    for _, w in edges[u]:
                        if w in preds:
                            preds[w] = [u if x == v else x for x in preds[w]]
                    nodes.remove(v)
                    preds.pop(v, None)
                    edges.pop(v, None)
                    merged = True
                    break
        if not merged:
            break

    dom = compute_dom(nodes, preds, 0)
    cap = captured_regs.get(pid, set())
    uv = upval_names.get(pid, {})

    def reg_ref(r):
        if r in cap:
            return f"u_{pid}_{r}"
        return f"z[{r}]"

    def reg_set(r, expr):
        return f"{reg_ref(r)} = {expr}"

    def prop_idx(base, key):
        if isinstance(key, str) and is_ident(key):
            return f"{base}.{key}"
        return f"{base}[{fmt_const(key)}]"

    def global_ref(key):
        if isinstance(key, str) and is_ident(key):
            return key
        return f"_env[{fmt_const(key)}]"

    n_params = 0
    is_vararg = False
    needs_sp = False
    needs_vargs = False
    needs_for = False
    for bi in nodes:
        for sub_bi in blocks[bi].get("chain", [bi]):
            b = blocks[sub_bi]
            for i in range(b["start"], b["end"]):
                if i in p["stub_indices"]:
                    continue
                op = p["opcodes"][i]
                if op == 54:
                    n_params = max(n_params, p["E"][i])
                elif op == 63:
                    n_params = max(n_params, p["S"][i])
                    is_vararg = True
                    needs_vargs = True
                elif op in (4, 14, 46, 50, 70, 71):
                    needs_sp = True
                elif op == 92 and (p["E"][i] == 0 or p["lp"][i] == 0):
                    needs_sp = True
                elif op in (48, 71):
                    needs_vargs = True
                elif op in (53, 83, 85, 98, 30):
                    needs_for = True

    params = [f"_p{k}" for k in range(1, n_params + 1)]
    if is_vararg or n_params == 0:
        params.append("...")
    param_str = ", ".join(params)

    def emit_block_folded(sub_blocks, pad, trailing_cond_insn=None):
        insns = []
        for sub_bi in sub_blocks:
            b = blocks[sub_bi]
            for i in range(b["start"], b["end"]):
                if i in p["stub_indices"]:
                    continue
                op = p["opcodes"][i]
                if op in UNCOND_JUMP_FIELD or op in COND_JUMP_FIELD:
                    continue
                insns.append(i)

        exprs = {}
        method_calls = {}
        stmts = []

        def rval(r):
            if r in cap:
                return f"u_{pid}_{r}"
            if r in exprs:
                return exprs[r]
            return f"z[{r}]"

        def flush_reg(r, visiting=None):
            if r not in exprs or r in cap:
                return
            if visiting is None:
                visiting = set()
            if r in visiting:
                return
            visiting.add(r)
            pat = re.compile(rf"\bz\[{r}\]")
            deps = [k for k, v in exprs.items() if k != r and pat.search(v)]
            for k in sorted(deps):
                flush_reg(k, visiting)
            if r in exprs:
                val = exprs.pop(r)
                stmts.append(f"{pad}z[{r}] = {val}")

        def flush_deps(target_r):
            pat = re.compile(rf"\bz\[{target_r}\]")
            to_flush = [k for k, v in exprs.items() if k != target_r and pat.search(v)]
            for k in sorted(to_flush):
                flush_reg(k)

        def flush_all():
            for r in sorted(list(exprs.keys())):
                flush_reg(r)
            method_calls.clear()

        def sync_to_z(start):
            s_caps = [f"z[{r}] = u_{pid}_{r}" for r in sorted(cap) if start <= r <= start + 12]
            if s_caps:
                stmts.append(f"{pad}{'; '.join(s_caps)}")

        def sync_from_z(start):
            s_caps = [f"u_{pid}_{r} = z[{r}]" for r in sorted(cap) if start <= r <= start + 12]
            if s_caps:
                return "; " + "; ".join(s_caps)
            return ""

        def is_pure_val(s):
            return not ("(" in s and "function(" not in s)

        def invalidate_dependents(target_r):
            pass

        for idx_pos, i in enumerate(insns):
            op = p["opcodes"][i]
            E = p["E"][i]
            S = p["S"][i]
            lp = p["lp"][i]
            l_raw = p["l"][i]
            G_raw = p["G"][i]
            Hp_raw = p["Hp"][i]
            l = fmt_const(l_raw)
            G = fmt_const(G_raw)
            Hp = fmt_const(Hp_raw)

            if op == 54:
                flush_all()
                assigns = [f"{reg_ref(r)} = _p{r}" for r in range(1, E + 1)]
                if assigns:
                    stmts.append(f"{pad}{'; '.join(assigns)}")
                continue
            if op == 63:
                flush_all()
                assigns = [f"{reg_ref(r)} = _p{r}" for r in range(1, S + 1)]
                if assigns:
                    stmts.append(f"{pad}{'; '.join(assigns)}")
                stmts.append(f"{pad}_vargs = {{ select({S + 1}, ...) }}")
                continue

            if op == 25:
                flush_deps(lp)
                if lp in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{lp} = {l}")
                else:
                    exprs[lp] = l
                continue
            if op == 58:
                g = global_ref(l_raw)
                flush_deps(lp)
                if lp in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{lp} = {g}")
                else:
                    exprs[lp] = g
                continue
            if op == 75:
                v = rval(lp)
                flush_deps(E)
                if E in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{E} = {v}")
                else:
                    exprs[E] = v
                continue
            if op == 116:
                v = prop_idx(rval(S), l_raw)
                flush_deps(lp)
                if lp in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{lp} = {v}")
                else:
                    exprs[lp] = v
                continue
            if op == 22:
                if S in cap or (S + 1) in cap:
                    flush_all()
                    obj = rval(lp)
                    stmts.append(f"{pad}{reg_set(S + 1, obj)}; {reg_set(S, prop_idx(obj, l_raw))}")
                else:
                    obj = rval(lp)
                    method_calls[S] = (obj, l_raw)
                    exprs[S + 1] = obj
                    exprs[S] = prop_idx(obj, l_raw)
                continue
            if op == 118:
                if S in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{S} = {{}}")
                else:
                    exprs[S] = "{}"
                continue
            if op == 1:
                v = f"({rval(S)} .. {rval(lp)})"
                if E in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{E} = {v}")
                else:
                    exprs[E] = v
                continue
            if op == 36:
                v = f"({rval(lp)} .. {l})"
                if S in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{S} = {v}")
                else:
                    exprs[S] = v
                continue
            if op == 51:
                v = f"({l} .. {rval(lp)})"
                if S in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{S} = {v}")
                else:
                    exprs[S] = v
                continue
            if op == 62:
                v = f"({rval(lp)} + {rval(E)})"
                if S in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{S} = {v}")
                else:
                    exprs[S] = v
                continue
            if op == 37:
                v = f"({rval(E)} + {G})"
                if lp in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{lp} = {v}")
                else:
                    exprs[lp] = v
                continue
            if op == 23:
                v = f"({Hp} + {rval(S)})"
                if E in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{E} = {v}")
                else:
                    exprs[E] = v
                continue
            if op == 7:
                v = f"({rval(S)} - {rval(E)})"
                if lp in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{lp} = {v}")
                else:
                    exprs[lp] = v
                continue
            if op == 84:
                v = f"({rval(lp)} - {l})"
                if S in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{S} = {v}")
                else:
                    exprs[S] = v
                continue
            if op == 40:
                v = f"({G} - {rval(E)})"
                if lp in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{lp} = {v}")
                else:
                    exprs[lp] = v
                continue
            if op == 6:
                v = f"({rval(lp)} * {rval(S)})"
                if E in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{E} = {v}")
                else:
                    exprs[E] = v
                continue
            if op == 80:
                v = f"({rval(S)} * {Hp})"
                if E in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{E} = {v}")
                else:
                    exprs[E] = v
                continue
            if op == 33:
                v = f"({l} * {rval(lp)})"
                if S in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{S} = {v}")
                else:
                    exprs[S] = v
                continue
            if op == 0:
                v = f"({rval(S)} / {rval(E)})"
                if lp in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{lp} = {v}")
                else:
                    exprs[lp] = v
                continue
            if op == 59:
                v = f"({rval(S)} / {Hp})"
                if E in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{E} = {v}")
                else:
                    exprs[E] = v
                continue
            if op == 61:
                v = f"({l} / {rval(S)})"
                if lp in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{lp} = {v}")
                else:
                    exprs[lp] = v
                continue
            if op == 68:
                v = f"(not {rval(E)})"
                if lp in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{lp} = {v}")
                else:
                    exprs[lp] = v
                continue
            if op in (45, 104):
                dst = lp if op == 45 else S
                v = f"(-{rval(E)})"
                if dst in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{dst} = {v}")
                else:
                    exprs[dst] = v
                continue
            if op == 88:
                v = f"(#{rval(lp)})"
                if S in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{S} = {v}")
                else:
                    exprs[S] = v
                continue
            if op in (15, 21):
                dst = E if op == 15 else S
                u_name = uv.get(lp, f"u_unk_{lp}")
                if dst in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{dst} = {u_name}")
                else:
                    exprs[dst] = u_name
                continue
            if op == 47:
                v = prop_idx(uv.get(lp, f"u_unk_{lp}"), G_raw)
                if E in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{E} = {v}")
                else:
                    exprs[E] = v
                continue
            if op == 112:
                v = prop_idx(uv.get(E, f"u_unk_{E}"), Hp_raw)
                if S in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{S} = {v}")
                else:
                    exprs[S] = v
                continue
            if op == 95:
                v = f"{rval(lp)}[{rval(E)}]"
                if S in cap:
                    flush_all()
                    stmts.append(f"{pad}u_{pid}_{S} = {v}")
                else:
                    exprs[S] = v
                continue

            if op in (42, 72, 107, 65, 3, 106, 108, 86):
                if op == 42:
                    base, nargs, ret = lp, 2, True
                elif op == 72:
                    base, nargs, ret = E, 1, True
                elif op == 107:
                    base, nargs, ret = E, 0, True
                elif op == 65:
                    base, nargs, ret = E, lp - 1, True
                elif op == 3:
                    base, nargs, ret = S, lp - 1, False
                elif op == 106:
                    base, nargs, ret = S, 1, False
                elif op == 108:
                    base, nargs, ret = E, 2, False
                else:
                    base, nargs, ret = lp, 0, False

                if base in method_calls and nargs >= 1:
                    obj, mname = method_calls.pop(base)
                    args = ", ".join(rval(r) for r in range(base + 2, base + 1 + nargs))
                    call_expr = f"{obj}:{mname}({args})" if is_ident(mname) else f"{rval(base)}({rval(base + 1)}{', ' + args if args else ''})"
                else:
                    args = ", ".join(rval(r) for r in range(base + 1, base + 1 + nargs))
                    call_expr = f"{rval(base)}({args})"

                for r in range(base, base + 1 + nargs):
                    exprs.pop(r, None)
                    method_calls.pop(r, None)
                flush_all()
                if ret:
                    stmts.append(f"{pad}{reg_set(base, call_expr)}")
                else:
                    stmts.append(f"{pad}{call_expr}")
                continue

            if op == 92:
                base, nargs, nres = S, E, lp
                if nargs == 0:
                    call_expr = f"{rval(base)}(_V(_sp, z, {base} + 1))"
                elif base in method_calls and nargs >= 2:
                    obj, mname = method_calls.pop(base)
                    args = ", ".join(rval(r) for r in range(base + 2, base + nargs))
                    call_expr = f"{obj}:{mname}({args})" if is_ident(mname) else f"{rval(base)}({rval(base + 1)}{', ' + args if args else ''})"
                else:
                    args = ", ".join(rval(r) for r in range(base + 1, base + nargs))
                    call_expr = f"{rval(base)}({args})"
                for r in range(base, base + max(nargs, 1)):
                    exprs.pop(r, None)
                    method_calls.pop(r, None)
                flush_all()
                if nres == 0:
                    if nargs == 0:
                        sync_to_z(base + 1)
                    stmts.append(f"{pad}do local _u, _f = _pack({call_expr}); _sp = _u + {base} - 1; for _o = 1, _u do z[{base} + _o - 1] = _f[_o] end{sync_from_z(base)} end")
                elif nres == 1:
                    if nargs == 0:
                        sync_to_z(base + 1)
                    stmts.append(f"{pad}{call_expr}")
                else:
                    if nargs == 0:
                        sync_to_z(base + 1)
                    lhs = ", ".join(reg_ref(r) for r in range(base, base + nres - 1))
                    stmts.append(f"{pad}{lhs} = {call_expr}")
                continue

            if op == 74:
                val = rval(E)
                if lp in exprs and exprs[lp] == "{}":
                    flush_reg(lp)
                else:
                    flush_all()
                stmts.append(f"{pad}{prop_idx(rval(lp), G_raw)} = {val}")
                continue
            if op == 97:
                if S in exprs and exprs[S] == "{}":
                    flush_reg(S)
                else:
                    flush_all()
                stmts.append(f"{pad}{prop_idx(rval(S), l_raw)} = {Hp}")
                continue
            if op == 43:
                k_expr = rval(E)
                v_expr = rval(S)
                flush_all()
                stmts.append(f"{pad}{rval(lp)}[{k_expr}] = {v_expr}")
                continue
            if op == 16:
                k_expr = rval(S)
                flush_all()
                stmts.append(f"{pad}{rval(E)}[{k_expr}] = {Hp}")
                continue

            if op == 93:
                v = rval(lp)
                flush_all()
                stmts.append(f"{pad}{global_ref(G_raw)} = {v}")
                continue
            if op == 10:
                flush_all()
                stmts.append(f"{pad}{global_ref(l_raw)} = {Hp}")
                continue
            if op == 79:
                flush_all()
                child = Hp_raw
                cid = child["__proto__"] if isinstance(child, dict) and "__proto__" in child else 0
                c_lines = lift_proto_full(ps, cid, upval_names, captured_regs, indent_level + 1)
                stmts.append(f"{pad}{reg_ref(E)} = {c_lines}")
                continue
            if op in (8, 115, 117):
                continue

            if op == 96:
                v = rval(S)
                flush_all()
                stmts.append(f"{pad}return {v}")
                continue
            if op == 38:
                vals = [rval(r) for r in range(S, S + E - 1)]
                flush_all()
                stmts.append(f"{pad}return {', '.join(vals)}")
                continue
            if op == 87:
                flush_all()
                stmts.append(f"{pad}return")
                continue
            if op == 77:
                args = ", ".join(rval(r) for r in range(S + 1, S + E))
                fn = rval(S)
                flush_all()
                stmts.append(f"{pad}return {fn}({args})")
                continue
            if op == 19:
                fn = rval(E)
                flush_all()
                stmts.append(f"{pad}return {fn}()")
                continue
            if op == 35:
                fn = rval(E)
                arg = rval(E + 1)
                flush_all()
                stmts.append(f"{pad}return {fn}({arg})")
                continue
            if op == 46:
                fn = rval(S)
                flush_all()
                stmts.append(f"{pad}return {fn}(_V(_sp, z, {S} + 1))")
                continue
            if op == 70:
                flush_all()
                stmts.append(f"{pad}return _V(_sp, z, {S})")
                continue

            flush_all()
            if op == 4:
                sync_to_z(lp + 1)
                stmts.append(f"{pad}{reg_ref(lp)}(_V(_sp, z, {lp} + 1)); _sp = {lp} - 1")
            elif op == 5:
                stmts.append(f"{pad}{reg_set(lp, 'z')}")
            elif op == 9:
                stmts.append(f"{pad}{reg_set(S, f'{reg_ref(lp)} ^ {reg_ref(E)}')}")
            elif op == 11:
                stmts.append(f"{pad}{prop_idx(reg_ref(lp), G_raw)} = {reg_ref(E)}")
            elif op == 13:
                stmts.append(f"{pad}{reg_set(S, f'bit32.bxor({reg_ref(lp)}, {reg_ref(E)})')}")
            elif op == 14:
                sync_to_z(S + 1)
                stmts.append(f"{pad}table.move(z, {S} + 1, _sp, {lp} + 1, {reg_ref(S)})")
            elif op == 17:
                stmts.append(f"{pad}{prop_idx(uv.get(lp, f'u_unk_{lp}'), l_raw)} = {reg_ref(S)}")
            elif op == 20:
                stmts.append(f"{pad}{prop_idx(uv.get(S, f'u_unk_{S}'), l_raw)} = {Hp}")
            elif op == 24:
                stmts.append(f"{pad}for _r = {E}, {S} do z[_r] = nil end")
            elif op == 31:
                stmts.append(f"{pad}{reg_set(lp, f'{reg_ref(S)} >= {reg_ref(E)}')}")
            elif op == 32:
                stmts.append(f"{pad}{uv.get(S, f'u_unk_{S}')}[{reg_ref(lp)}] = {l}")
            elif op == 34:
                stmts.append(f"{pad}{reg_set(E, f'{Hp} ^ {reg_ref(S)}')}")
            elif op == 41:
                u_name = uv.get(lp, f"u_unk_{lp}")
                stmts.append(f"{pad}{reg_set(E, f'{u_name}[{reg_ref(S)}]')}")
            elif op == 44:
                stmts.append(f"{pad}{uv.get(S, f'u_unk_{S}')}[{reg_ref(lp)}] = {l}")
            elif op == 48:
                stmts.append(f"{pad}{reg_set(lp, '_vargs[_vy]')}")
            elif op == 49:
                stmts.append(f"{pad}{prop_idx(uv.get(E, f'u_unk_{E}'), G_raw)} = {Hp}")
            elif op == 50:
                sync_to_z(E + 1)
                stmts.append(f"{pad}{reg_set(E, f'{reg_ref(E)}(_V(_sp, z, {E} + 1))')}; _sp = {E}")
            elif op == 52:
                stmts.append(f"{pad}{uv.get(S, f'u_unk_{S}')}[{reg_ref(lp)}] = {reg_ref(E)}")
            elif op == 55:
                u_name = uv.get(lp, f"u_unk_{lp}")
                stmts.append(f"{pad}{reg_set(S, f'{u_name}[{reg_ref(E)}]')}")
            elif op == 56:
                stmts.append(f"{pad}{reg_set(E, f'{reg_ref(S)} % {reg_ref(lp)}')}")
            elif op == 60:
                stmts.append(f"{pad}{reg_set(S, f'{reg_ref(lp)} == {reg_ref(E)}')}")
            elif op == 64:
                stmts.append(f"{pad}{reg_set(lp, f'{reg_ref(E)} ^ {G}')}")
            elif op == 66:
                stmts.append(f"{pad}{prop_idx(uv.get(E, f'u_unk_{E}'), G_raw)} = {reg_ref(lp)}")
            elif op == 67:
                stmts.append(f"{pad}{uv.get(E, f'u_unk_{E}')} = {Hp}")
            elif op == 71:
                stmts.append(f"{pad}do local _r = select('#', ...) - _zp - 1; if _r < 0 then _r = -1 end; for _w = 0, _r do z[{S} + _w] = _vargs[_vy + _w] end; _sp = {S} + _r end")
            elif op == 78:
                assigns = [f"_t[{S + k}] = {reg_ref(lp + k)}" for k in range(1, E + 1)]
                stmts.append(f"{pad}do local _t = {reg_ref(lp)}; {'; '.join(assigns)} end")
            elif op == 81:
                stmts.append(f"{pad}{reg_set(E, f'{reg_ref(S)} <= {reg_ref(lp)}')}")
            elif op == 85:
                stmts.append(f"{pad}_X = _up[5]; _Dp = _up[4]; _a = _up[1]; _up = _up[2]")
            elif op == 90:
                stmts.append(f"{pad}{reg_set(E, 'nil')}")
            elif op == 91:
                stmts.append(f"{pad}{uv.get(S, f'u_unk_{S}')}[{E}] = {reg_ref(lp)}")
            elif op == 102:
                stmts.append(f"{pad}{uv.get(S, f'u_unk_{S}')}[{reg_ref(E)}] = {reg_ref(lp)}")
            elif op == 105:
                stmts.append(f"{pad}{reg_set(S, '_self_fn')}")
            elif op == 109:
                stmts.append(f"{pad}{uv.get(E, f'u_unk_{E}')} = {reg_ref(S)}")
            elif op == 110:
                stmts.append(f"{pad}{reg_set(S, f'table.create({lp})')}")
            elif op == 111:
                stmts.append(f"{pad}{reg_set(lp, f'{reg_ref(E)} < {reg_ref(S)}')}")
            elif op == 113:
                stmts.append(f"{pad}{reg_set(S, f'{Hp} / {l}')}")
            elif op == 114:
                stmts.append(f"{pad}{reg_set(lp, f'{reg_ref(E)} == {G}')}")
            elif op == 120:
                stmts.append(f"{pad}{reg_set(lp, f'{reg_ref(S)} % {l}')}")

        if not trailing_cond_insn:
            flush_all()
        return stmts, exprs

    def emit_cond(last, exprs=None):
        def rr(r):
            if exprs and r in exprs and r not in cap:
                return exprs[r]
            return reg_ref(r)

        op = p["opcodes"][last]
        E = p["E"][last]
        S = p["S"][last]
        lp = p["lp"][last]
        l = fmt_const(p["l"][last])
        G = fmt_const(p["G"][last])
        Hp = fmt_const(p["Hp"][last])

        if op == 2:
            return f"not ({rr(lp)} < {rr(S)})", ""
        if op == 12:
            return f"not {rr(E)}", ""
        if op == 26:
            return f"{rr(S)} < {rr(E)}", ""
        if op == 27:
            return f"{rr(S)} ~= {Hp}", ""
        if op == 28:
            return f"{rr(lp)} == {rr(E)}", ""
        if op == 29:
            return f"{Hp} < {rr(S)}", ""
        if op == 30:
            return "_tfor_ok", f"local _tfor_ok, _tfor_u, _tfor_r = _X(); if _tfor_ok then {reg_ref(lp + 1)} = _tfor_u; {reg_ref(lp + 2)} = _tfor_r end"
        if op == 39:
            return f"not ({rr(lp)} <= {l})", ""
        if op == 57:
            return f"{rr(lp)} ~= {rr(E)}", ""
        if op == 73:
            return f"not ({G} < {rr(lp)})", ""
        if op == 82:
            return f"not ({G} <= {rr(E)})", ""
        if op == 89:
            return f"not ({rr(lp)} < {l})", ""
        if op == 94:
            return f"{rr(S)} == {Hp}", ""
        if op == 98:
            return "_for_ok", f"_X = _X + _a; local _for_ok = (_a <= 0) and (_X >= _Dp) or (_X <= _Dp); if _for_ok then {reg_ref(E + 3)} = _X end"
        if op == 99:
            return f"{rr(lp)}", ""
        if op == 103:
            return f"not ({rr(S)} <= {rr(E)})", ""
        return "false", ""

    def emit_pre(last):
        op = p["opcodes"][last]
        E = p["E"][last]
        S = p["S"][last]
        if op == 53:
            return f"_up = {{[2] = _up, [1] = _a, [4] = _Dp, [5] = _X}}; _a = {reg_ref(S + 2)} + 0; _Dp = {reg_ref(S + 1)} + 0; _X = {reg_ref(S)} - _a"
        if op == 83:
            return f"_up = {{[2] = _up, [1] = _a, [4] = _Dp, [5] = _X}}; _sp = {E}; _X = _mk_tfor({reg_ref(E)}, {reg_ref(E + 1)}, {reg_ref(E + 2)})"
        return ""

    base_pad = "    " * indent_level
    inner_pad = "    " * (indent_level + 1)
    lines = []
    if pid == 0:
        lines.append(f"local function _main({param_str})")
    else:
        lines.append(f"function({param_str})")

    for r in sorted(cap):
        lines.append(f"{inner_pad}local u_{pid}_{r}")

    lines.append(f"{inner_pad}local z = {{}}")
    if needs_sp:
        lines.append(f"{inner_pad}local _sp = 1")
    if needs_vargs:
        lines.append(f"{inner_pad}local _vy, _zp, _vargs = 1, 0, nil")
    if needs_for:
        lines.append(f"{inner_pad}local _up, _a, _Dp, _X = nil, nil, nil, nil")

    back_edges = set()
    loop_headers = {}
    for u in nodes:
        for _, v in edges.get(u, []):
            if v in dom.get(u, set()):
                back_edges.add((u, v))
                loop_headers.setdefault(v, set()).add(u)

    fwd_succ = {u: [] for u in nodes}
    for u in nodes:
        for _, v in edges.get(u, []):
            if (u, v) not in back_edges and v not in fwd_succ[u]:
                fwd_succ[u].append(v)

    post_reach = {u: {u} for u in nodes}
    changed = True
    while changed:
        changed = False
        for u in nodes:
            for v in fwd_succ[u]:
                before = len(post_reach[u])
                post_reach[u] |= post_reach[v]
                if len(post_reach[u]) != before:
                    changed = True

    def find_merge(a, b):
        common = post_reach[a] & post_reach[b]
        if not common:
            return None
        best = None
        best_sz = -1
        for c in common:
            sz = len(post_reach[c])
            if sz > best_sz:
                best_sz = sz
                best = c
        return best

    def is_reducible():
        for h, back_srcs in loop_headers.items():
            loop_body = {h}
            st_l = list(back_srcs)
            while st_l:
                cur = st_l.pop()
                if cur not in loop_body:
                    loop_body.add(cur)
                    for pr in preds.get(cur, []):
                        if pr not in loop_body and (pr, cur) not in back_edges:
                            st_l.append(pr)
            for node in loop_body:
                if node != h:
                    for pr in preds.get(node, []):
                        if pr not in loop_body:
                            return False
        return True

    def emit_node_body(bi, pad, has_cond=False):
        chain = blocks[bi].get("chain", [bi])
        stmts, exprs = emit_block_folded(chain, pad, trailing_cond_insn=has_cond)
        lines.extend(stmts)
        last_b = blocks[chain[-1]]
        return last_b["end"] - 1, exprs

    def emit_region(bi, stop_set, cur_pad, loop_hdr=None):
        while bi is not None and bi not in stop_set:
            if bi in loop_headers and bi != loop_hdr:
                loop_body = {bi}
                st_l = list(loop_headers[bi])
                while st_l:
                    cur = st_l.pop()
                    if cur not in loop_body:
                        loop_body.add(cur)
                        for pr in preds.get(cur, []):
                            if pr not in loop_body and (pr, cur) not in back_edges:
                                st_l.append(pr)
                exits = set()
                for n_b in loop_body:
                    for _, dst in edges.get(n_b, []):
                        if dst not in loop_body:
                            exits.add(dst)
                exit_node = next(iter(exits)) if len(exits) == 1 else None
                lines.append(f"{cur_pad}while true do")
                emit_region(bi, stop_set | exits, cur_pad + "    ", loop_hdr=bi)
                lines.append(f"{cur_pad}end")
                bi = exit_node
                continue

            chain = blocks[bi].get("chain", [bi])
            last_peek = blocks[chain[-1]]["end"] - 1
            is_cond = last_peek >= 0 and p["opcodes"][last_peek] in COND_JUMP_FIELD
            last, exprs = emit_node_body(bi, cur_pad, has_cond=False)
            targets = edges.get(bi, [])
            if last >= 0 and p["opcodes"][last] in UNCOND_JUMP_FIELD:
                pre = emit_pre(last)
                if pre:
                    lines.append(f"{cur_pad}{pre}")
                if not targets:
                    break
                nxt = targets[0][1]
                if (bi, nxt) in back_edges:
                    break
                if nxt in stop_set:
                    if loop_hdr is not None and nxt != loop_hdr:
                        lines.append(f"{cur_pad}break")
                    break
                bi = nxt
            elif is_cond:
                cond, pre = emit_cond(last)
                if pre:
                    lines.append(f"{cur_pad}{pre}")
                t_b = next((tb for k, tb in targets if k == "true"), None)
                f_b = next((tb for k, tb in targets if k == "false"), None)
                if t_b is not None and f_b is not None:
                    if (bi, t_b) in back_edges and f_b in stop_set:
                        lines.append(f"{cur_pad}if not ({cond}) then break end")
                        break
                    if (bi, f_b) in back_edges and t_b in stop_set:
                        lines.append(f"{cur_pad}if {cond} then break end")
                        break
                    if (bi, t_b) in back_edges:
                        lines.append(f"{cur_pad}if {cond} then continue end")
                        bi = f_b
                        continue
                    if (bi, f_b) in back_edges:
                        lines.append(f"{cur_pad}if not ({cond}) then continue end")
                        bi = t_b
                        continue
                    merge = find_merge(t_b, f_b)
                    inner_stop = set(stop_set)
                    if merge is not None:
                        inner_stop.add(merge)
                    lines.append(f"{cur_pad}if {cond} then")
                    if t_b not in inner_stop:
                        emit_region(t_b, inner_stop, cur_pad + "    ", loop_hdr)
                    elif loop_hdr is not None and t_b in stop_set and t_b != merge:
                        lines.append(f"{cur_pad}    break")
                    if f_b not in inner_stop:
                        lines.append(f"{cur_pad}else")
                        emit_region(f_b, inner_stop, cur_pad + "    ", loop_hdr)
                    elif loop_hdr is not None and f_b in stop_set and f_b != merge:
                        lines.append(f"{cur_pad}else")
                        lines.append(f"{cur_pad}    break")
                    lines.append(f"{cur_pad}end")
                    bi = merge if (merge is not None and merge not in stop_set) else None
                    if bi is None and merge is not None and loop_hdr is not None and merge != loop_hdr:
                        lines.append(f"{cur_pad}break")
                else:
                    break
            elif last >= 0 and p["opcodes"][last] in RETURN_OPS:
                break
            elif len(targets) == 1:
                nxt = targets[0][1]
                if (bi, nxt) in back_edges:
                    break
                if nxt in stop_set:
                    if loop_hdr is not None and nxt != loop_hdr:
                        lines.append(f"{cur_pad}break")
                    break
                bi = nxt
            else:
                break

    def can_structure():
        if not is_reducible():
            return False
        for bi in nodes:
            for _, v in edges.get(bi, []):
                if (bi, v) not in back_edges and len(preds.get(v, [])) > 2:
                    return False
        return True

    if can_structure():
        emit_region(0, set(), inner_pad)
        lines.append(f"{base_pad}end")
        return "\n".join(lines)

    lines.append(f"{inner_pad}local _pc = 0")
    lines.append(f"{inner_pad}while true do")
    first = True
    for bi in nodes:
        kw = "if" if first else "elseif"
        first = False
        lines.append(f"{inner_pad}    {kw} _pc == {bi} then")
        b_pad = inner_pad + "        "
        chain = blocks[bi].get("chain", [bi])
        last_peek = blocks[chain[-1]]["end"] - 1
        is_cond = last_peek >= 0 and p["opcodes"][last_peek] in COND_JUMP_FIELD
        last, exprs = emit_node_body(bi, b_pad, has_cond=False)
        targets = edges.get(bi, [])
        if last >= 0 and p["opcodes"][last] in UNCOND_JUMP_FIELD:
            pre = emit_pre(last)
            if pre:
                lines.append(f"{b_pad}{pre}")
            lines.append(f"{b_pad}_pc = {targets[0][1]}" if targets else f"{b_pad}break")
        elif is_cond:
            cond, pre = emit_cond(last)
            if pre:
                lines.append(f"{b_pad}{pre}")
            t_b = next((tb for k, tb in targets if k == "true"), None)
            f_b = next((tb for k, tb in targets if k == "false"), None)
            if t_b is not None and f_b is not None:
                lines.append(f"{b_pad}if {cond} then _pc = {t_b} else _pc = {f_b} end")
            elif t_b is not None:
                lines.append(f"{b_pad}if {cond} then _pc = {t_b} else break end")
            elif f_b is not None:
                lines.append(f"{b_pad}if {cond} then break else _pc = {f_b} end")
            else:
                lines.append(f"{b_pad}break")
        elif last >= 0 and p["opcodes"][last] in RETURN_OPS:
            pass
        elif len(targets) == 1:
            lines.append(f"{b_pad}_pc = {targets[0][1]}")
        else:
            lines.append(f"{b_pad}break")
    lines.append(f"{inner_pad}    else")
    lines.append(f"{inner_pad}        break")
    lines.append(f"{inner_pad}    end")
    lines.append(f"{inner_pad}end")
    lines.append(f"{base_pad}end")
    return "\n".join(lines)


def main():
    in_path = sys.argv[1] if len(sys.argv) > 1 else "unpacked_protos.json"
    out_path = sys.argv[2] if len(sys.argv) > 2 else "deobfuscated.luau"
    with open(in_path, "r", encoding="utf-8") as f:
        ps = json.load(f)
    for p in ps:
        patch_proto(p)
    upval_names, captured_regs = resolve_upvals(ps)

    header = """local _env = (getfenv and getfenv(0)) or _G

local function _V(k, t, i)
    i = i or 1
    k = k or #t
    if k < i then
        return
    end
    return table.unpack(t, i, k)
end

local function _pack(...)
    return select("#", ...), { ... }
end

local function _mk_tfor(fn, state, init)
    local co = coroutine.wrap(function(...)
        coroutine.yield()
        for k, v in ... do
            coroutine.yield(true, k, v)
        end
    end)
    co(fn, state, init)
    return co
end
"""
    main_code = lift_proto_full(ps, 0, upval_names, captured_regs, 0)
    full = header + "\n" + main_code + "\n\nreturn _main()\n"
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(full)
    print("generated", out_path, "lines:", full.count("\n") + 1, "bytes:", len(full))


if __name__ == "__main__":
    main()

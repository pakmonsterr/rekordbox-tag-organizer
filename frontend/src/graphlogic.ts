// Client-side mirror of backend graph rules (domain/graph.py) for instant feedback.
// The server re-validates on save; it is the authority.

import type { GNode } from "./api";

export type Problem = { node: string | null; message: string };

export const normName = (s: string) => s.trim().split(/\s+/).join(" ").toLowerCase();

export function slugify(name: string, taken: Set<string>): string {
  const base = name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "") || "genre";
  let k = base;
  for (let i = 2; taken.has(k); i++) k = `${base}-${i}`;
  return k;
}

export function ancestors(nodes: Map<string, GNode>, key: string): Set<string> {
  const out = new Set<string>();
  const stack = [...(nodes.get(key)?.parents ?? [])];
  while (stack.length) {
    const p = stack.pop()!;
    if (out.has(p) || !nodes.has(p)) continue;
    out.add(p);
    stack.push(...nodes.get(p)!.parents);
  }
  return out;
}

export function descendants(nodes: Map<string, GNode>, key: string): Set<string> {
  const kids = new Map<string, string[]>();
  for (const n of nodes.values()) for (const p of n.parents) kids.set(p, [...(kids.get(p) ?? []), n.key]);
  const out = new Set<string>();
  const stack = [...(kids.get(key) ?? [])];
  while (stack.length) {
    const c = stack.pop()!;
    if (out.has(c)) continue;
    out.add(c);
    stack.push(...(kids.get(c) ?? []));
  }
  return out;
}

/** Why adding parent→child would be invalid, or null if it is fine. */
export function edgeProblem(nodes: Map<string, GNode>, parent: string, child: string): string | null {
  const p = nodes.get(parent), c = nodes.get(child);
  if (!p || !c) return "unknown genre";
  if (parent === child) return `cycle: ${c.name} → ${c.name}`;
  if (c.parents.includes(parent)) return `${p.name} is already a parent of ${c.name}`;
  if (ancestors(nodes, parent).has(child)) return `cycle: ${c.name} is already above ${p.name}`;
  if (p.level >= c.level)
    return `level rule: parent '${p.name}' (L${p.level}) must be above child '${c.name}' (L${c.level})`;
  return null;
}

/**
 * Parents `child` should have after adding `parent`, keeping the list minimal: any existing parent
 * that is already an ancestor of the new one is dropped (house → tech house makes EDM → tech house
 * redundant). If the new parent is itself already implied by an existing parent, `implied` names
 * that parent and nothing changes.
 */
export function addParent(nodes: Map<string, GNode>, child: string, parent: string):
  { parents: string[]; dropped: string[]; implied: string | null } {
  const cur = nodes.get(child)?.parents ?? [];
  const via = cur.find((p) => ancestors(nodes, p).has(parent)) ?? null;
  if (via) return { parents: [...cur], dropped: [], implied: via };
  const above = ancestors(nodes, parent);
  const dropped = cur.filter((p) => above.has(p));
  return { parents: [...cur.filter((p) => !above.has(p)), parent], dropped, implied: null };
}

/** Why `key` can't move to `level`, or null if it can (R-GRAPH-3). */
export function levelProblem(nodes: Map<string, GNode>, key: string, level: number): string | null {
  const n = nodes.get(key);
  if (!n) return "unknown genre";
  if (level < 0) return "levels start at L0";
  for (const p of n.parents) {
    const pn = nodes.get(p);
    if (!pn) continue;
    if (pn.level === level) return `“${n.name}” can't be in the same level as its parent “${pn.name}” (L${pn.level}).`;
    if (pn.level > level) return `“${n.name}” must be in a level below its parent “${pn.name}” (L${pn.level}).`;
  }
  for (const c of nodes.values()) {
    if (!c.parents.includes(key)) continue;
    if (c.level === level) return `“${n.name}” can't be in the same level as its child “${c.name}” (L${c.level}).`;
    if (c.level < level) return `“${n.name}” must stay above its child “${c.name}” (L${c.level}).`;
  }
  return null;
}

export function problems(list: GNode[]): Problem[] {
  const out: Problem[] = [];
  const nodes = new Map(list.map((n) => [n.key, n]));
  const seen = new Map<string, string>();
  for (const n of list) {
    if (!n.name.trim()) out.push({ node: n.key, message: `'${n.key}': name is empty` });
    if (n.color && !/^#[0-9a-fA-F]{6}$/.test(n.color)) out.push({ node: n.key, message: `'${n.name}': color must look like #ff8800` });
    if (!Number.isInteger(n.level) || n.level < 0) out.push({ node: n.key, message: `'${n.name}': level must be ≥ 0` });
    const nn = normName(n.name);
    if (seen.has(nn)) out.push({ node: n.key, message: `duplicate name '${n.name}'` });
    else seen.set(nn, n.key);
    for (const p of n.parents) {
      const pn = nodes.get(p);
      if (!pn) out.push({ node: n.key, message: `'${n.name}': parent '${p}' does not exist` });
      else if (pn.level >= n.level)
        out.push({ node: n.key, message: `level rule: parent '${pn.name}' (L${pn.level}) must be above child '${n.name}' (L${n.level})` });
    }
  }
  return out;
}

"""Step 13: explainer figures for the five centrality measures of step 12, on one real function.

For documentation and meetings: shows degree, betweenness, PageRank, Katz and closeness on the
actual data-flow graph (Joern DDG) of one function from the COSMIC dataset. The figures carry only
titles, scores and the source footer; the explanation (definitions and the worked numbers behind
the top node of each measure) is printed to the terminal. The graph is built exactly as in step 12
(same loader, same METHOD/METHOD_RETURN removal, same roles), so the figures show the inputs
the step-12 features are computed from.

Outputs (figures/centrality/explainer/):
  fig0_<id>_code_and_graph.png     source code next to its data-flow graph, nodes coloured by role
  fig1_<id>_degree.png ... fig5_<id>_closeness.png    one figure per measure
  fig6_<id>_all_measures.png       the five measures side by side
  scores_<id>.csv                  every node's score on every measure

Run: uv run python scripts/13_centrality_explainer.py [--example code_cosmic_0859]
"""

import argparse
import html
import importlib.util
import re
import textwrap
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import networkx as nx
import numpy as np
import pandas as pd
from matplotlib.colors import LinearSegmentedColormap

ROOT = Path(__file__).resolve().parents[1]
DERIVED = ROOT / "data" / "derived"
OUT = ROOT / "figures" / "centrality" / "explainer"

_spec = importlib.util.spec_from_file_location("centrality_step", ROOT / "scripts" / "12_centrality.py")
s12 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(s12)

TEXT, TEXT_2, GRID = s12.TEXT, s12.TEXT_2, s12.GRID
ROLE_COLOR = s12.ROLE_COLOR
ROLE_NAME = {"param": "Parameter (~Entry)", "read": '"Read"-style call', "write": '"Write"-style call',
             "exit": "Return / output (~Exit)", None: "Other step"}
# Sequential blue ramp (reference palette, steps 100 -> 650): light = low score, dark = high.
SEQ = LinearSegmentedColormap.from_list("seq_blue", ["#cce3fd", "#84b9f3", "#338ced", "#1b64be", "#0f4a96"])
NODE_LINE = re.compile(r'^"(\d+)" \[label = <(.*)> \]$', re.MULTILINE)
ALPHA = s12.KATZ_ALPHA

MEASURES = {
    "degree": dict(
        title="Degree: how many data links touch this step?",
        what="Count every arrow into or out of the node.",
        cosmic="A step that many values pass to or from is busy, but degree ignores where the step sits in the flow."),
    "betweenness": dict(
        title="Betweenness: is this step a bottleneck?",
        what="Over all ordered pairs of other nodes (A, B), the share whose shortest route from A to B passes "
             "through this node (a pair with no route counts as 0).",
        cosmic="High for steps in the middle of the flow that data must pass through; 0 for pure sources and "
               "pure end points."),
    "pagerank": dict(
        title="PageRank: where does data end up?",
        what="A walker follows the arrows; 15% of the time (and at dead ends) it jumps to a random node. "
             "Score = share of time spent at the node. All scores add up to 1.",
        cosmic="Collects at the end of the data flow (returns, writes), weighted by how important the feeding "
               "nodes are."),
    "katz": dict(
        title="Katz: how much data flows into this step, near and far?",
        what=f"1 for the node itself, plus {ALPHA} for each arrow in, {ALPHA}² for each 2-step path in, "
             f"{ALPHA}³ for each 3-step path, and so on (right panel: arrows and paths out). "
             "Longer chains count less.",
        cosmic="Like in-degree, but also rewards steps that are fed by long chains of earlier steps."),
    "closeness": dict(
        title="Closeness: how near are the steps it connects to?",
        what="Of the nodes that can reach this node, how many steps away they are on average (closer = higher), "
             "scaled down when only a few nodes can reach it.",
        cosmic="High for steps that sit just after many others; low for steps reached by few nodes or only "
               "through long chains."),
}
DIRECTIONAL = {"katz", "closeness"}


def node_lines(dot):
    """Source line of each PDG node (the number after the last comma of the label's first line)."""
    out = {}
    for nid, label in NODE_LINE.findall(dot):
        head = html.unescape(label).split("<BR/>")[0]
        tail = head.rsplit(",", 1)[-1].strip()
        out[nid] = int(tail) if tail.isdigit() else None
    return out


def short(code, n=26):
    code = " ".join(code.split())
    return code if len(code) <= n else code[: n - 1] + "…"


def node_label(d, width=20):
    """Short, recognisable label: calls by name, assignments by target, the rest by code."""
    code = " ".join(d["code"].split())
    kind = d["kind"]
    if kind == "<operator>.assignment":
        text = code.split(" = ", 1)[0] + " = …"
    elif not (kind.isupper() or kind.startswith("<operator>")):
        text = f"{kind}()"
    else:
        text = code
    line = f"L{d['line']}" if d["line"] else ""
    return f"{line}\n{short(text, width)}"


SUP = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")


def scores(g):
    rev = g.reverse(copy=True)
    return {
        "degree": dict(g.degree()),
        "betweenness": nx.betweenness_centrality(g, normalized=True),
        "pagerank": nx.pagerank(g),
        "katz_in": nx.katz_centrality(g, alpha=ALPHA, beta=1.0, normalized=False, max_iter=10000),
        "katz_out": nx.katz_centrality(rev, alpha=ALPHA, beta=1.0, normalized=False, max_iter=10000),
        "closeness_in": nx.closeness_centrality(g),
        "closeness_out": nx.closeness_centrality(rev),
    }


def layout(g):
    """Left-to-right layers in data-flow order (graph must be acyclic), spread vertically."""
    layers = list(nx.topological_generations(g))
    pos = {}
    for x, nodes in enumerate(layers):
        nodes = sorted(nodes, key=lambda n: (g.nodes[n]["line"] or 0, n))
        ys = np.linspace(0.5, -0.5, len(nodes)) if len(nodes) > 1 else [0.0]
        for n, y in zip(nodes, ys):
            pos[n] = (x, y * min(1.0, 0.45 * len(nodes)))
    return pos, len(layers)


def worked(measure, g, sc, top, way="in"):
    """One-line worked calculation for the top node of a measure, using the graph itself."""
    name = short(g.nodes[top]["code"], 30)
    n = len(g)
    if measure == "degree":
        return f"Top: {name}: {g.in_degree(top)} arrows in + {g.out_degree(top)} out = {g.degree(top)}."
    if measure == "betweenness":
        raw = nx.betweenness_centrality(g, normalized=False)[top]
        return (f"Top: {name}: on the shortest route for {raw:g} of the (n−1)(n−2) = {(n-1)*(n-2)} "
                f"ordered pairs → {raw:g} / {(n-1)*(n-2)} = {sc['betweenness'][top]:.3f}.")
    if measure == "pagerank":
        return (f"Top: {name}: the walker spends {sc['pagerank'][top]:.1%} of its time here "
                f"(an even share would be 1/{n} = {1/n:.1%}).")
    h = g if way == "in" else g.reverse(copy=True)
    if measure == "katz":
        a = nx.to_numpy_array(h, nodelist=list(h))
        i = list(h).index(top)
        terms, ak = [], np.eye(len(h))
        for k in range(1, len(h)):
            ak = ak @ a
            c = int(round(ak[:, i].sum()))
            if c:
                terms.append(f"{ALPHA}{str(k).translate(SUP)}×{c}" if k > 1 else f"{ALPHA}×{c}")
        word = "into" if way == "in" else "out of"
        return (f"Top: {name}: paths {word} it by length → 1 + " + " + ".join(terms)
                + f" = {sc['katz_' + way][top]:.3f}.")
    if measure == "closeness":
        d = nx.single_source_shortest_path_length(h.reverse(copy=True), top)
        d.pop(top)
        word = "can reach it" if way == "in" else "it can reach"
        m, tot = len(d), sum(d.values())
        return (f"Top: {name}: {m} nodes {word}, {tot} steps in total → ({m}/{tot}) × ({m}/{n - 1}) "
                f"= {sc['closeness_' + way][top]:.3f}.")
    raise ValueError(measure)


def draw(ax, g, pos, values=None, top=None, label_values=True, fmt="{:.2f}"):
    if values is None:
        colors = [ROLE_COLOR[g.nodes[n]["role"]] for n in g]
        sizes = 900
    else:
        v = np.array([values[n] for n in g], dtype=float)
        lo, hi = v.min(), v.max()
        z = (v - lo) / (hi - lo) if hi > lo else np.zeros_like(v)
        colors = [SEQ(x) for x in z]
        sizes = 900
    nx.draw_networkx_edges(g, pos, ax=ax, edge_color="#a3a29a", arrowsize=13, width=1.3, node_size=900,
                           arrowstyle="-|>", connectionstyle="arc3,rad=0.08")
    nx.draw_networkx_nodes(g, pos, ax=ax, node_size=sizes, node_color=colors, edgecolors="white", linewidths=2)
    if top is not None:
        tops = [top] if not isinstance(top, (list, tuple)) else list(top)
        nx.draw_networkx_nodes(g, pos, nodelist=tops, ax=ax, node_size=1500, node_color="none",
                               edgecolors=TEXT, linewidths=1.8)
    for n, (x, y) in pos.items():
        drop = 0.085 if round(x) % 2 == 0 else 0.2  # stagger alternate columns so labels never collide
        ax.text(x, y - drop, node_label(g.nodes[n]), ha="center", va="top", fontsize=7, color=TEXT_2,
                linespacing=1.15)
        if values is not None and label_values:
            is_top = top is not None and n in ([top] if not isinstance(top, (list, tuple)) else top)
            ax.text(x, y + 0.11, fmt.format(values[n]), ha="center", va="bottom", fontsize=8,
                    color=TEXT, fontweight="bold" if is_top else "normal")
    xs = [p[0] for p in pos.values()]
    ax.set_xlim(min(xs) - 0.6, max(xs) + 0.6)
    ax.set_ylim(-0.85, 0.7)
    ax.set_axis_off()


def argmax_all(values):
    best = max(values.values())
    return [n for n, v in values.items() if np.isclose(v, best)]


def footer(fig, fid, r, y=0.0):
    width_in = fig.get_size_inches()[0]
    fig.text(0.01, y, textwrap.fill(f"{fid}: {r['func_name']} from {r['repository']} (CodeSearchNet, {r['url']}). "
             f"Released COSMIC labels: E {r['entry']} R {r['read']} W {r['write']} X {r['exit']}. "
             "Graph: Joern data-dependence edges; METHOD/METHOD_RETURN hubs removed (as in step 12).",
             int(width_in * 17)), fontsize=7, color=TEXT_2, va="top")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--example", default="code_cosmic_0859")
    args = ap.parse_args()
    fid = args.example
    OUT.mkdir(parents=True, exist_ok=True)

    df = pd.read_csv(DERIVED / "repaired" / "code_cosmic_repaired.csv").set_index("id")
    r = df.loc[fid]
    dot = (DERIVED / "joern" / "cosmic" / "pdg" / f"{fid}.dot").read_text()
    g = s12.load_graph(dot)
    lines = node_lines(dot)
    for n in g:
        g.nodes[n]["line"] = lines.get(n)
    if not nx.is_directed_acyclic_graph(g):
        raise SystemExit(f"{fid} has cycles; pick an acyclic example for the layered layout")
    sc = scores(g)
    pos, n_layers = layout(g)
    width = max(11, 1.45 * n_layers + 1)

    # Scores table (all nodes, all measures).
    rows = [{"node": n, "line": g.nodes[n]["line"], "code": g.nodes[n]["code"], "role": g.nodes[n]["role"],
             **{k: round(v[n], 4) for k, v in sc.items()}} for n in g]
    pd.DataFrame(rows).sort_values(["line", "node"]).to_csv(OUT / f"scores_{fid}.csv", index=False)

    # fig0: code next to graph.
    src = r["code_restored"].expandtabs(4).splitlines()
    shown = [f"{i:>3}  {s if len(s) <= 90 else s[:89] + '…'}" for i, s in enumerate(src, start=1)]
    fig = plt.figure(figsize=(width + 6.5, 6.2))
    gs = fig.add_gridspec(1, 2, width_ratios=[6.5, width])
    axc, axg = fig.add_subplot(gs[0]), fig.add_subplot(gs[1])
    axc.set_axis_off()
    axc.text(0, 1, "\n".join(shown),
             family="monospace", fontsize=7.2, va="top", ha="left", color=TEXT, transform=axc.transAxes)
    axc.set_title("Source code", fontsize=10)
    draw(axg, g, pos)
    axg.set_title("Data-flow graph", fontsize=10)
    axg.legend(handles=[plt.Line2D([], [], marker="o", ls="", ms=9, color=ROLE_COLOR[k]) for k in ROLE_NAME],
               labels=list(ROLE_NAME.values()), loc="upper left", bbox_to_anchor=(0, 0.02), ncol=5, fontsize=8)
    fig.suptitle(f"{r['func_name']}: source code and data-flow graph", x=0.01, ha="left",
                 fontsize=12, fontweight="bold", color=TEXT)
    footer(fig, fid, r, y=-0.04)
    fig.savefig(OUT / f"fig0_{fid}_code_and_graph.png")
    plt.close(fig)

    # fig1-5: one figure per measure. Katz and closeness get two panels (incoming / outgoing).
    fmts = {"degree": "{:.0f}", "betweenness": "{:.3f}", "pagerank": "{:.3f}", "katz": "{:.3f}",
            "closeness": "{:.3f}"}
    explain = []
    for i, (m, spec) in enumerate(MEASURES.items(), start=1):
        ways = ["in", "out"] if m in DIRECTIONAL else [None]
        fig, axes = plt.subplots(1, len(ways), figsize=(width * len(ways) + 0.5, 5.2), squeeze=False)
        notes = []
        for ax, way in zip(axes[0], ways):
            key = f"{m}_{way}" if way else m
            tops = argmax_all(sc[key])
            draw(ax, g, pos, sc[key], top=tops, fmt=fmts[m])
            if way:
                ax.set_title({"in": "Arrows in", "out": "Arrows out"}[way], fontsize=10)
            notes.append((f"[{way}] " if way else "") + worked(m, g, sc, tops[0], way or "in")
                         + (f" ({len(tops)} nodes tie.)" if len(tops) > 1 else ""))
        fig.suptitle(f"{spec['title'].split(':')[0]}: {r['func_name']}", x=0.01, ha="left", fontsize=12,
                     fontweight="bold", color=TEXT)
        explain.append((f"fig{i}_{fid}_{m}.png", spec, notes))
        footer(fig, fid, r, y=0.0)
        fig.savefig(OUT / f"fig{i}_{fid}_{m}.png")
        plt.close(fig)

    # fig6: all five side by side (incoming direction for Katz/closeness, as NetworkX defines them).
    fig, axes = plt.subplots(5, 1, figsize=(width, 23))
    for ax, (m, spec) in zip(axes, MEASURES.items()):
        key = f"{m}_in" if m in DIRECTIONAL else m
        draw(ax, g, pos, sc[key], top=argmax_all(sc[key]), fmt=fmts[m])
        ax.set_title(spec["title"].split(":")[0] + (" (arrows in)" if m in DIRECTIONAL else ""), fontsize=10)
    fig.suptitle(f"Five centrality measures on the same function ({r['func_name']})", x=0.01, ha="left",
                 fontsize=13, fontweight="bold", color=TEXT, y=1.0)
    footer(fig, fid, r, y=0.0)
    fig.tight_layout(rect=(0, 0.01, 1, 0.985))
    fig.savefig(OUT / f"fig6_{fid}_all_measures.png")
    plt.close(fig)

    print(pd.DataFrame(rows).set_index("code").drop(columns=["node"]).round(3).to_string())
    print("\nHow to read fig1-fig6: number above each node = its score; darker blue = higher within that "
          "panel; ringed node(s) = highest.")
    for name, spec, notes in explain:
        print(f"\n{name}\n  {spec['title']}\n  How it is computed: {spec['what']}\n"
              f"  What it tells us: {spec['cosmic']}")
        for n in notes:
            print(f"  {n}")
    print(f"\nfigures in {OUT.relative_to(ROOT)}/")


if __name__ == "__main__":
    main()

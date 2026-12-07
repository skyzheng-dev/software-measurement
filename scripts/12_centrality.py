"""Step 12: graph-centrality features from the Joern PDGs, and how they relate to the labels.

Builds one directed graph per function from its PDG (data-dependence edges only), gives each node
a role, and computes per-role centrality features:

  Graph: DDG edges from data/derived/joern/<ds>/pdg/<id>.dot. The METHOD node (linked to nearly
  every node with an empty "DDG: " edge) and METHOD_RETURN (collects everything) are dropped:
  they are hubs by construction and would dominate every centrality score. Isolated nodes are
  dropped too.
  Roles (keyword lists reused from step 7, so definitions cannot drift):
    param  PARAM nodes other than self/cls                         ~ Entry
    read   call nodes whose name has a READ_WORDS word             ~ Read
    write  call nodes whose name has a WRITE_WORDS word            ~ Write
    exit   RETURN nodes and calls whose name has an EXIT_WORDS word ~ Exit
  Per role: max betweenness (normalized), max PageRank, max degree (in + out), max Katz and max
  closeness. 0 if the role is absent. Plus graph-level node count, density and max betweenness.
  Katz and closeness are directional. Each role is scored in the direction its data moves in
  COSMIC: param and read are sources (data enters the process there and flows OUT along DDG
  edges), write and exit are sinks (data leaves the process there, so it arrives along IN
  edges). NetworkX scores incoming edges, so source roles are scored on the reversed graph.
  (Every PARAM node has in-degree 0, so incoming Katz/closeness would be constant for Entry.)
  Katz: alpha = 0.1, beta = 1, not normalized, so scores are comparable across functions.
  It converges only if alpha < 1 / spectral radius; the largest radius in the data is 8
  (limit 0.125). A function where it fails gets NaN and is reported.

Outputs:
  data/derived/features/centrality_{cosmic,microm}.csv       features (gitignored)
  figures/centrality/correlations_cosmic.csv                 Spearman vs. COSMIC labels
  figures/centrality/partial_cosmic.csv                      same, controlling for counts
  figures/centrality/fig1_example_<id>.png                   worked example graph
  figures/centrality/fig2_correlation_cosmic.png             heatmap

Run: uv run python scripts/12_centrality.py [--example code_cosmic_1745]
"""

import argparse
import html
import importlib.util
import re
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
FEATS = DERIVED / "features"
OUT = ROOT / "figures" / "centrality"

_spec = importlib.util.spec_from_file_location("joern_step", ROOT / "scripts" / "07_extract_joern.py")
step7 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(step7)

LABELS = {"cosmic": ["entry", "read", "write", "exit", "cfp"],
          "microm": ["interaction", "communication", "process", "microm"]}
ROLES = ["param", "read", "write", "exit"]
METRICS = ["betweenness", "pagerank", "degree", "katz", "closeness"]
SOURCE_ROLES = {"param", "read"}  # scored on outgoing edges for Katz/closeness
KATZ_ALPHA = 0.1
# Count features each role's centrality is compared against (partial correlation).
CONTROLS = {"param": ["jn_params"], "read": ["jn_calls_read"], "write": ["jn_calls_write"],
            "exit": ["jn_calls_exit", "jn_returns"]}

NODE = re.compile(r'^"(\d+)" \[label = <(.*)> \]$', re.MULTILINE)
EDGE = re.compile(r'^\s*"(\d+)" -> "(\d+)"\s+\[ label = "DDG: ?(.*)"\]', re.MULTILINE)

BLUE, ORANGE, AQUA, GRAY, RED = "#2a78d6", "#eb6834", "#1baf7a", "#c3c2b7", "#e34948"
TEXT, TEXT_2, GRID, MID = "#0b0b0b", "#52514e", "#e4e3df", "#f0efec"
ROLE_COLOR = {"param": AQUA, "read": BLUE, "write": ORANGE, "exit": "#7a5af5", None: GRAY}
plt.rcParams.update({"font.size": 9, "axes.edgecolor": GRID, "axes.labelcolor": TEXT_2,
                     "axes.titlecolor": TEXT, "axes.titlesize": 11, "axes.titleweight": "bold",
                     "axes.titlelocation": "left", "xtick.color": TEXT_2, "ytick.color": TEXT_2,
                     "legend.frameon": False, "figure.dpi": 150, "savefig.dpi": 300,
                     "savefig.bbox": "tight"})


def role(kind, code):
    if kind == "PARAM":
        return None if code in ("self", "cls") else "param"
    if kind == "RETURN":
        return "exit"
    if kind.isupper() or kind.startswith("<operator>"):  # IDENTIFIER, LITERAL, operators ...
        return None
    w = step7.words(kind)
    for r, vocab in [("read", step7.READ_WORDS), ("write", step7.WRITE_WORDS), ("exit", step7.EXIT_WORDS)]:
        if w & vocab:
            return r
    return None


def load_graph(dot):
    g = nx.DiGraph()
    for nid, label in NODE.findall(dot):
        parts = html.unescape(label).split("<BR/>")
        kind = parts[0].rsplit(",", 1)[0].strip()
        code = parts[1] if len(parts) > 1 else ""
        if kind in ("METHOD", "METHOD_RETURN"):
            continue
        g.add_node(nid, kind=kind, code=code, role=role(kind, code))
    for a, b, _ in EDGE.findall(dot):
        if a in g and b in g and a != b:
            g.add_edge(a, b)
    g.remove_nodes_from([n for n in list(g) if g.degree(n) == 0])
    return g


def centrality(g):
    feats = {"cen_nodes": g.number_of_nodes(), "cen_density": nx.density(g) if len(g) > 1 else 0.0}
    if len(g) == 0:
        return {**feats, "cen_max_betweenness": 0.0,
                **{f"cen_{r}_{m}": 0.0 for r in ROLES for m in METRICS}}
    bet = nx.betweenness_centrality(g, normalized=True)
    pr = nx.pagerank(g)
    deg = dict(g.degree())
    rev = g.reverse(copy=False)
    katz = {"in": katz_or_nan(g), "out": katz_or_nan(rev)}
    clo = {"in": nx.closeness_centrality(g), "out": nx.closeness_centrality(rev)}
    feats["cen_max_betweenness"] = max(bet.values())
    for r in ROLES:
        nodes = [n for n, d in g.nodes(data=True) if d["role"] == r]
        way = "out" if r in SOURCE_ROLES else "in"
        for m, vals in [("betweenness", bet), ("pagerank", pr), ("degree", deg),
                        ("katz", katz[way]), ("closeness", clo[way])]:
            feats[f"cen_{r}_{m}"] = max((vals[n] for n in nodes), default=0.0)
    return feats


def katz_or_nan(g):
    """Katz on incoming edges; NaN for every node if the power iteration does not converge."""
    try:
        return nx.katz_centrality(g, alpha=KATZ_ALPHA, beta=1.0, normalized=False, max_iter=10000)
    except nx.PowerIterationFailedConvergence:
        return {n: float("nan") for n in g}


def partial_spearman(df, x, y, controls):
    """Spearman correlation of x and y after regressing both (ranked) on the ranked controls."""
    r = df[[x, y] + controls].rank()
    a = np.column_stack([np.ones(len(r))] + [r[c] for c in controls])
    res = [r[v] - a @ np.linalg.lstsq(a, r[v], rcond=None)[0] for v in (x, y)]
    return float(np.corrcoef(*res)[0, 1])


def example_figure(g, fid, name, labels, path):
    bet = nx.betweenness_centrality(g, normalized=True)
    if nx.is_directed_acyclic_graph(g):
        for layer, nodes in enumerate(nx.topological_generations(g)):
            for n in nodes:
                g.nodes[n]["layer"] = layer
        pos = nx.multipartite_layout(g, subset_key="layer")
    else:
        pos = nx.spring_layout(g, seed=1)
    fig, ax = plt.subplots(figsize=(13, 6.5))
    nx.draw_networkx_edges(g, pos, ax=ax, edge_color=GRAY, arrowsize=12, width=1.2,
                           node_size=[300 + 4000 * bet[n] for n in g], connectionstyle="arc3,rad=0.06")
    nx.draw_networkx_nodes(g, pos, ax=ax, node_size=[300 + 4000 * bet[n] for n in g],
                           node_color=[ROLE_COLOR[g.nodes[n]["role"]] for n in g],
                           edgecolors="white", linewidths=2)
    for n, (x, y) in pos.items():
        code = g.nodes[n]["code"]
        code = code if len(code) <= 22 else code[:20] + "…"
        ax.text(x, y - 0.06, f"{code}\nbetweenness {bet[n]:.2f}", ha="center", va="top", fontsize=7,
                color=TEXT if bet[n] > 0 else TEXT_2)
    ax.legend(handles=[plt.Line2D([], [], marker="o", ls="", ms=9, color=ROLE_COLOR[r]) for r in
                       ["param", "read", "write", "exit", None]],
              labels=["Parameter (~Entry)", '"Read"-style call', '"Write"-style call',
                      "Return / output (~Exit)", "Other"],
              loc="upper left", bbox_to_anchor=(0, -0.06), ncol=5, fontsize=8.5)
    ax.set_axis_off()
    ax.set_title(f"Data flow inside {name}: bigger node = higher betweenness")
    fig.text(0.01, -0.03, f"{fid}. Arrows are Joern data dependencies (DDG); METHOD/METHOD_RETURN hubs removed. "
             f"Released labels: E {labels['entry']} R {labels['read']} W {labels['write']} X {labels['exit']}.",
             fontsize=8, color=TEXT_2, transform=fig.transFigure)
    fig.savefig(path)
    plt.close(fig)


def heatmap(corr, partial, n, path):
    cols = LABELS["cosmic"]
    fig, axes = plt.subplots(1, 2, figsize=(11, 0.26 * len(corr) + 1.6), sharey=True,
                             gridspec_kw={"width_ratios": [5, 4]})
    cmap = LinearSegmentedColormap.from_list("bmr", [BLUE, MID, RED])
    lim = 0.35
    for ax, mat, title in [(axes[0], corr[cols], f"Spearman ρ with COSMIC labels (n = {n})"),
                           (axes[1], partial, "…after controlling for the matching count")]:
        ax.imshow(mat.values, cmap=cmap, vmin=-lim, vmax=lim, aspect="auto")
        ax.set_xticks(range(mat.shape[1]), [c.upper() if c == "cfp" else c.capitalize() for c in mat.columns])
        ax.xaxis.tick_top()
        ax.tick_params(length=0)
        for s in ax.spines.values():
            s.set_visible(False)
        for i in range(mat.shape[0]):
            for j in range(mat.shape[1]):
                v = mat.values[i, j]
                if not np.isnan(v):
                    ax.text(j, i, f"{v:+.2f}", ha="center", va="center", fontsize=7,
                            color="white" if abs(v) > 0.6 * lim else TEXT)
        ax.set_title(title, pad=24, fontsize=10)
    axes[0].set_yticks(range(len(corr)), corr.index)
    fig.savefig(path)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--example", default="code_cosmic_1745")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    for ds, labels in LABELS.items():
        df = pd.read_csv(DERIVED / "repaired" / f"code_{ds}_repaired.csv")
        df = df[df["usable"]]
        pdg = DERIVED / "joern" / ds / "pdg"
        rows = [{"id": i, **centrality(load_graph((pdg / f"{i}.dot").read_text()))} for i in df["id"]]
        cen = pd.DataFrame(rows)
        cen.to_csv(FEATS / f"centrality_{ds}.csv", index=False)
        katz_fail = cen.filter(like="_katz").isna().any(axis=1).sum()
        print(f"{ds}: centrality for {len(cen)} functions, {cen.shape[1] - 1} features, "
              f"Katz did not converge for {katz_fail}")
        if ds != "cosmic":
            continue
        m = df.merge(pd.read_csv(FEATS / f"joern_{ds}.csv"), on="id").merge(cen, on="id")
        feats = [c for c in cen.columns if c != "id" and m[c].nunique() > 1]
        corr = m[feats + labels].corr("spearman").loc[feats, labels]
        corr.round(4).to_csv(OUT / f"correlations_{ds}.csv")
        part = pd.DataFrame(np.nan, index=feats, columns=["entry", "read", "write", "exit"])
        for f in feats:
            r = next((r for r in ROLES if f.startswith(f"cen_{r}_")), None)
            if r:
                for lab in part.columns:
                    part.loc[f, lab] = partial_spearman(m, f, lab, CONTROLS[r] + ["jn_pdg_nodes"])
        part.round(4).to_csv(OUT / f"partial_{ds}.csv")
        heatmap(corr, part, len(m), OUT / f"fig2_correlation_{ds}.png")
        print(pd.concat({"rho": corr, "partial": part}, axis=1).round(2).to_string())

        ex = m.set_index("id").loc[args.example]
        example_figure(load_graph((pdg / f"{args.example}.dot").read_text()), args.example,
                       ex["func_name"], ex, OUT / f"fig1_example_{args.example}.png")
    print(f"figures in {OUT.relative_to(ROOT)}/")


if __name__ == "__main__":
    main()

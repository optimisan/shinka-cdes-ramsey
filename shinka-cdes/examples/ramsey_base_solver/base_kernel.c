/*
 * Trusted compiled kernel of the Ramsey BASE SOLVER: multiword bitset graphs (n <= 4096)
 * and an exact BBMC-style clique search (San Segundo's bitset branch-and-bound with greedy
 * sequential colouring bounds). Run on the complement graph, it finds independent sets.
 *
 * Built and loaded by base_kernel.py. NOTHING here is evolved. Every graph property the
 * evaluator scores is computed by this file (and re-checked by a pure-Python path in tests).
 *
 * One search routine, three modes, always restricted to a vertex subset of the graph:
 *   MODE_DECIDE (0): is there a clique of size t?        returns 1 (out = the clique), 0, or -1 (node limit)
 *   MODE_COUNT  (1): how many cliques of size t (capped)? returns the count; stats[1] = aborted
 *   MODE_MAX    (2): largest clique (at least t if any)  returns its size (out = it); stats[1] = aborted
 *   MODE_LIST   (3): up to cap cliques of size t          returns how many (out = cap*t ids); stats[1] = aborted
 * stats[0] = search nodes used. limit <= 0 means no node limit.
 */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef uint64_t u64;
#define POP(x) __builtin_popcountll(x)
#define CTZ(x) __builtin_ctzll(x)
#define MAXN 4096

enum { MODE_DECIDE = 0, MODE_COUNT = 1, MODE_MAX = 2, MODE_LIST = 3 };

typedef struct {
    int n, W;
    u64 *adj;   /* n*W words */
    u64 *cmp;   /* complement, no loops */
} BG;

static inline int words(int n) { return (n + 63) / 64; }

static void fill_cmp(BG *g) {
    int n = g->n, W = g->W;
    for (int u = 0; u < n; u++) {
        u64 *a = g->adj + (long)u * W, *c = g->cmp + (long)u * W;
        a[u >> 6] &= ~((u64)1 << (u & 63));
        for (int w = 0; w < W; w++) c[w] = ~a[w];
        c[u >> 6] &= ~((u64)1 << (u & 63));
        if (n & 63) c[W - 1] &= ((u64)1 << (n & 63)) - 1;
    }
}

/* ================================ graphs ================================ */

BG *bg_new(int n, const u64 *rows) {
    if (n < 1 || n > MAXN) return NULL;
    BG *g = (BG *)calloc(1, sizeof(BG));
    g->n = n; g->W = words(n);
    g->adj = (u64 *)calloc((size_t)n * g->W, sizeof(u64));
    g->cmp = (u64 *)calloc((size_t)n * g->W, sizeof(u64));
    memcpy(g->adj, rows, sizeof(u64) * (size_t)n * g->W);
    if (n & 63)
        for (int u = 0; u < n; u++) g->adj[(long)u * g->W + g->W - 1] &= ((u64)1 << (n & 63)) - 1;
    fill_cmp(g);
    return g;
}

/* Circulant on Z_n: u ~ v iff (v - u) mod n or (u - v) mod n is in dists (values in 1..n-1). */
BG *bg_circulant(int n, const int *dists, int nd) {
    if (n < 1 || n > MAXN) return NULL;
    BG *g = (BG *)calloc(1, sizeof(BG));
    g->n = n; g->W = words(n);
    g->adj = (u64 *)calloc((size_t)n * g->W, sizeof(u64));
    g->cmp = (u64 *)calloc((size_t)n * g->W, sizeof(u64));
    char *in = (char *)calloc(n, 1);
    for (int i = 0; i < nd; i++) {
        int d = ((dists[i] % n) + n) % n;
        if (d) { in[d] = 1; in[n - d] = 1; }
    }
    int *off = (int *)malloc(sizeof(int) * n), no = 0;
    for (int d = 1; d < n; d++) if (in[d]) off[no++] = d;
    for (int u = 0; u < n; u++) {
        u64 *a = g->adj + (long)u * g->W;
        for (int i = 0; i < no; i++) { int v = (u + off[i]) % n; a[v >> 6] |= (u64)1 << (v & 63); }
    }
    free(in); free(off);
    fill_cmp(g);
    return g;
}

void bg_free(BG *g) {
    if (!g) return;
    free(g->adj); free(g->cmp); free(g);
}

int bg_n(const BG *g) { return g->n; }
int bg_W(const BG *g) { return g->W; }
void bg_rows(const BG *g, u64 *out) { memcpy(out, g->adj, sizeof(u64) * (size_t)g->n * g->W); }

/* ============================ BBMC search core ============================ */

typedef struct {
    int m, W;
    u64 *a;            /* local adjacency, m*W, vertices relabelled in colouring order */
    int t, mode;
    long cap, count;
    long long nodes, limit;
    int abort;
    int *cur, *best, bestsz;
    int *list;         /* MODE_LIST output, local ids, cap*t */
    u64 *Pbuf;         /* (m+2)*W: candidate set per depth */
    int *Lv, *Lc;      /* (m+1)*m: branching list per depth */
    u64 *U, *Q;
} BB;

/* returns 1 to stop the whole search */
static int expand(BB *b, int depth, u64 *P) {
    b->nodes++;
    if (b->limit > 0 && b->nodes > b->limit) { b->abort = 1; return 1; }
    const int W = b->W;
    int need = b->t - depth;
    if (need <= 1) {
        /* any vertex of P completes a clique of size t (need==1); need<=0 only in MAX mode */
        int pc = 0;
        for (int w = 0; w < W; w++) pc += POP(P[w]);
        if (b->mode == MODE_COUNT) {
            b->count += pc;
            if (b->count >= b->cap) { b->count = b->cap; return 1; }
            return 0;
        }
        if (b->mode == MODE_LIST) {
            for (int w = 0; w < W; w++) {
                u64 x = P[w];
                while (x) {
                    b->cur[depth] = w * 64 + CTZ(x); x &= x - 1;
                    memcpy(b->list + (long)b->count * b->t, b->cur, sizeof(int) * b->t);
                    if (++b->count >= b->cap) return 1;
                }
            }
            return 0;
        }
        if (b->mode == MODE_DECIDE) {
            if (pc == 0) return 0;
            for (int w = 0; w < W; w++) if (P[w]) { b->cur[depth] = w * 64 + CTZ(P[w]); break; }
            memcpy(b->best, b->cur, sizeof(int) * (depth + 1));
            b->bestsz = depth + 1;
            return 1;
        }
        /* MAX mode falls through to the general branch below */
    }
    int *Lv = b->Lv + (long)depth * b->m, *Lc = b->Lc + (long)depth * b->m;
    int nL = 0, k = 0;
    u64 *U = b->U, *Q = b->Q;
    int lo = W, hi = -1;
    for (int w = 0; w < W; w++) if (P[w]) { if (lo == W) lo = w; hi = w; }
    if (hi < 0) {
        if (b->mode == MODE_MAX && depth >= b->t) {
            memcpy(b->best, b->cur, sizeof(int) * depth); b->bestsz = depth; b->t = depth + 1;
        }
        return 0;
    }
    for (int w = lo; w <= hi; w++) U[w] = P[w];
    int kmin = need < 1 ? 1 : need;
    int left = 1;
    while (left) {
        k++;
        for (int w = lo; w <= hi; w++) Q[w] = U[w];
        for (int w = lo; w <= hi; w++) {
            while (Q[w]) {
                int bit = CTZ(Q[w]);
                int v = w * 64 + bit;
                u64 mb = ~((u64)1 << bit);
                U[w] &= mb; Q[w] &= mb;
                const u64 *av = b->a + (long)v * W;
                for (int x = w; x <= hi; x++) Q[x] &= ~av[x];
                if (k >= kmin) { Lv[nL] = v; Lc[nL] = k; nL++; }
            }
        }
        left = 0;
        for (int w = lo; w <= hi; w++) if (U[w]) { left = 1; break; }
    }
    if (b->mode == MODE_MAX && depth >= b->t) {   /* C itself is a clique of the target size */
        memcpy(b->best, b->cur, sizeof(int) * depth); b->bestsz = depth; b->t = depth + 1;
    }
    u64 *NP = b->Pbuf + (long)(depth + 1) * W;
    for (int i = nL - 1; i >= 0; i--) {
        if (depth + Lc[i] < b->t) return 0;
        int v = Lv[i];
        b->cur[depth] = v;
        const u64 *av = b->a + (long)v * W;
        if (b->mode != MODE_MAX && depth + 1 == b->t) {   /* only reached when t == 1 */
            if (b->mode == MODE_DECIDE) { memcpy(b->best, b->cur, sizeof(int) * (depth + 1)); b->bestsz = depth + 1; return 1; }
            if (b->mode == MODE_LIST) memcpy(b->list + (long)b->count * b->t, b->cur, sizeof(int) * b->t);
            if (++b->count >= b->cap) return 1;
        } else {
            for (int w = 0; w < W; w++) NP[w] = (w >= lo && w <= hi) ? (P[w] & av[w]) : 0;
            if (expand(b, depth + 1, NP)) return 1;
        }
        P[v >> 6] &= ~((u64)1 << (v & 63));
    }
    return 0;
}

/* Build the local graph on `subset` (NULL = all vertices) of g (or its complement), in
 * min-width order: repeatedly remove a vertex of least remaining degree and put it last. */
static int bb_init(BB *b, const BG *g, int comp, const u64 *subset, int *map) {
    int n = g->n, W = g->W;
    const u64 *src = comp ? g->cmp : g->adj;
    int m = 0;
    for (int v = 0; v < n; v++)
        if (!subset || ((subset[v >> 6] >> (v & 63)) & 1)) map[m++] = v;
    b->m = m;
    if (m == 0) return 0;
    int Wm = words(m);
    b->W = Wm;
    /* adjacency in subset order */
    u64 *tmp = (u64 *)calloc((size_t)m * Wm, sizeof(u64));
    int *pos = (int *)malloc(sizeof(int) * n);
    for (int v = 0; v < n; v++) pos[v] = -1;
    for (int i = 0; i < m; i++) pos[map[i]] = i;
    for (int i = 0; i < m; i++) {
        const u64 *row = src + (long)map[i] * W;
        u64 *t = tmp + (long)i * Wm;
        for (int w = 0; w < W; w++) {
            u64 x = row[w];
            if (subset) x &= subset[w];
            while (x) {
                int v = w * 64 + CTZ(x); x &= x - 1;
                int j = pos[v];
                t[j >> 6] |= (u64)1 << (j & 63);
            }
        }
    }
    /* min-width ordering */
    int *deg = (int *)malloc(sizeof(int) * m), *order = (int *)malloc(sizeof(int) * m);
    char *gone = (char *)calloc(m, 1);
    for (int i = 0; i < m; i++) {
        int d = 0; const u64 *t = tmp + (long)i * Wm;
        for (int w = 0; w < Wm; w++) d += POP(t[w]);
        deg[i] = d;
    }
    for (int k = m - 1; k >= 0; k--) {
        int bi = -1;
        for (int i = 0; i < m; i++) if (!gone[i] && (bi < 0 || deg[i] < deg[bi])) bi = i;
        gone[bi] = 1; order[k] = bi;
        const u64 *t = tmp + (long)bi * Wm;
        for (int w = 0; w < Wm; w++) {
            u64 x = t[w];
            while (x) { int j = w * 64 + CTZ(x); x &= x - 1; if (!gone[j]) deg[j]--; }
        }
    }
    int *inv = (int *)malloc(sizeof(int) * m);
    for (int k = 0; k < m; k++) inv[order[k]] = k;
    b->a = (u64 *)calloc((size_t)m * Wm, sizeof(u64));
    for (int i = 0; i < m; i++) {
        const u64 *t = tmp + (long)i * Wm;
        u64 *dst = b->a + (long)inv[i] * Wm;
        for (int w = 0; w < Wm; w++) {
            u64 x = t[w];
            while (x) { int j = w * 64 + CTZ(x); x &= x - 1; int q = inv[j]; dst[q >> 6] |= (u64)1 << (q & 63); }
        }
    }
    int *map2 = (int *)malloc(sizeof(int) * m);
    for (int k = 0; k < m; k++) map2[k] = map[order[k]];
    memcpy(map, map2, sizeof(int) * m);
    free(map2); free(inv); free(gone); free(order); free(deg); free(pos); free(tmp);
    b->Pbuf = (u64 *)calloc((size_t)(m + 2) * Wm, sizeof(u64));
    b->Lv = (int *)malloc(sizeof(int) * (size_t)(m + 1) * m);
    b->Lc = (int *)malloc(sizeof(int) * (size_t)(m + 1) * m);
    b->U = (u64 *)calloc(Wm, sizeof(u64));
    b->Q = (u64 *)calloc(Wm, sizeof(u64));
    b->cur = (int *)calloc(m + 1, sizeof(int));
    b->best = (int *)calloc(m + 1, sizeof(int));
    return m;
}

static void bb_free(BB *b) {
    free(b->a); free(b->Pbuf); free(b->Lv); free(b->Lc); free(b->U); free(b->Q);
    free(b->cur); free(b->best);
}

long long bg_clique(const BG *g, int comp, const u64 *subset, int mode, int t, long cap,
                    long long limit, int *out, long long *stats) {
    BB b; memset(&b, 0, sizeof b);
    int *map = (int *)malloc(sizeof(int) * g->n);
    int m = bb_init(&b, g, comp, subset, map);
    stats[0] = 0; stats[1] = 0;
    long long ret = 0;
    if (mode == MODE_MAX) {
        if (m == 0) { free(map); return 0; }
        b.mode = MODE_MAX; b.t = t > 1 ? t : 1; b.bestsz = 0; b.limit = limit;
        b.cap = 1;
        u64 *P = b.Pbuf;
        for (int i = 0; i < m; i++) P[i >> 6] |= (u64)1 << (i & 63);
        expand(&b, 0, P);
        for (int i = 0; i < b.bestsz; i++) out[i] = map[b.best[i]];
        ret = b.bestsz;
    } else {
        if (t <= 0) { free(map); bb_free(&b); return 1; }   /* the empty clique */
        if (m < t) { free(map); bb_free(&b); return 0; }
        b.mode = mode; b.t = t; b.cap = cap > 0 ? cap : 1; b.limit = limit;
        if (mode == MODE_LIST) b.list = out;   /* caller provides cap*t ints; filled with local ids */
        u64 *P = b.Pbuf;
        for (int i = 0; i < m; i++) P[i >> 6] |= (u64)1 << (i & 63);
        int stop = expand(&b, 0, P);
        if (mode == MODE_DECIDE) {
            if (b.abort) ret = -1;
            else if (stop && b.bestsz == t) { for (int i = 0; i < t; i++) out[i] = map[b.best[i]]; ret = 1; }
            else ret = 0;
        } else {
            ret = b.count;
            if (mode == MODE_LIST)
                for (long i = 0; i < (long)b.count * t; i++) out[i] = map[out[i]];
        }
    }
    stats[0] = b.nodes; stats[1] = b.abort;
    bb_free(&b);
    free(map);
    return ret;
}

/* Greedy sequential colouring of g (or its complement) restricted to the vertices of
 * `order`, visited in that order: colour[i] (1-based) is the colour of order[i]. It is a proper
 * colouring, so after re-sorting the vertices by colour, a clique whose last vertex has colour c
 * has at most c vertices. checker.py uses this to split a whole-graph search into independent
 * rooted subproblems, exactly as BBMC branches at its root. */
void bg_order_colours(const BG *g, int comp, const int *order, int m, int *colour) {
    int W = g->W;
    const u64 *src = comp ? g->cmp : g->adj;
    /* classes[c] = bitset of vertices with colour c+1 */
    u64 *classes = (u64 *)calloc((size_t)(m + 1) * W, sizeof(u64));
    int nc = 0;
    for (int i = 0; i < m; i++) {
        int v = order[i];
        const u64 *av = src + (long)v * W;
        int c = 0;
        for (; c < nc; c++) {
            const u64 *cl = classes + (long)c * W;
            int clash = 0;
            for (int w = 0; w < W; w++) if (cl[w] & av[w]) { clash = 1; break; }
            if (!clash) break;
        }
        if (c == nc) nc++;
        classes[(long)c * W + (v >> 6)] |= (u64)1 << (v & 63);
        colour[i] = c + 1;
    }
    free(classes);
}

/* Circulant fast path for search loops: the number of K_k inside N(0) of the circulant on
 * Z_n with distance set `dists` (that is, #K_(k+1) through vertex 0), capped. Builds only the
 * neighbourhood graph (2|S| vertices), so it costs microseconds. stats as in bg_clique. */
long long bg_circ_nbhd_cliques(int n, const int *dists, int nd, int k, long cap, long long limit,
                               long long *stats) {
    stats[0] = 0; stats[1] = 0;
    if (n < 3 || n > MAXN) return -1;
    char *in = (char *)calloc(n, 1);
    for (int i = 0; i < nd; i++) {
        int d = ((dists[i] % n) + n) % n;
        if (d) { in[d] = 1; in[n - d] = 1; }
    }
    int *vs = (int *)malloc(sizeof(int) * n), m = 0;
    for (int d = 1; d < n; d++) if (in[d]) vs[m++] = d;
    if (m == 0) { free(in); free(vs); return k <= 0 ? 1 : 0; }
    int W = words(m);
    u64 *rows = (u64 *)calloc((size_t)m * W, sizeof(u64));
    for (int i = 0; i < m; i++)
        for (int j = i + 1; j < m; j++)
            if (in[vs[j] - vs[i]]) {
                rows[(long)i * W + (j >> 6)] |= (u64)1 << (j & 63);
                rows[(long)j * W + (i >> 6)] |= (u64)1 << (i & 63);
            }
    BG *g = bg_new(m, rows);
    int *out = (int *)malloc(sizeof(int) * (m + 1));
    long long c = bg_clique(g, 0, NULL, MODE_COUNT, k, cap, limit, out, stats);
    free(out); bg_free(g); free(rows); free(vs); free(in);
    return c;
}

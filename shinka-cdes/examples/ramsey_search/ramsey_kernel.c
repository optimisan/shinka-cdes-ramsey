/*
 * Trusted compiled kernel for Ramsey graph search (n <= 64, rows are uint64 bitmasks).
 *
 * Built and loaded by ramsey_kernel.py; NOTHING in this file is evolved. Evolved solvers
 * reach it through ctx.kernel and keep their own search logic in Python: the kernel only
 * supplies the hot primitives (clique counting, per-pair deltas, finding a violated set).
 *
 * Counting convention matches ramsey_core.count_cliques: each k-clique is counted once,
 * and the result is min(true count, cap).
 *
 * Work limit: when g_limit > 0, a call gives up after g_limit search nodes, sets g_abort,
 * and returns a lower bound. The caller must check rk_aborted(). Harness calls use no limit.
 */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef uint64_t u64;
#define POP(x) __builtin_popcountll(x)
#define CTZ(x) __builtin_ctzll(x)

static long g_nodes = 0, g_limit = 0;
static int g_abort = 0;

typedef struct {
    int n;
    u64 full;
    u64 adj[64];
    u64 cmp[64];
} RG;

static inline u64 full_mask(int n) { return n >= 64 ? ~(u64)0 : (((u64)1 << n) - 1); }

static long count_k(const u64 *a, u64 cand, int k, long cap) {
    if (k <= 0) return 1;
    int pc = POP(cand);
    if (pc < k) return 0;
    if (k == 1) return pc < cap ? pc : cap;
    if (g_limit && ++g_nodes > g_limit) { g_abort = 1; return 0; }
    long total = 0;
    u64 c = cand;
    if (k == 2) {
        while (c) {
            int v = CTZ(c);
            c &= c - 1;
            total += POP(c & a[v]);
            if (total >= cap) return cap;
        }
        return total;
    }
    while (c) {
        int v = CTZ(c);
        c &= c - 1;
        u64 nxt = c & a[v];
        if (POP(nxt) >= k - 1) {
            total += count_k(a, nxt, k - 1, cap - total);
            if (total >= cap) return cap;
            if (g_abort) return total;
        }
    }
    return total;
}

static void reset_work(long limit) { g_nodes = 0; g_limit = limit; g_abort = 0; }

/* ---- xorshift RNG for randomised search order ---- */
static inline u64 xs(u64 *s) {
    u64 x = *s;
    x ^= x << 13; x ^= x >> 7; x ^= x << 17;
    return *s = x;
}

static int find_k(const u64 *a, u64 cand, int k, const int *order, int n, int *out, int depth) {
    if (k == 0) return 1;
    for (int i = 0; i < n; i++) {
        int v = order[i];
        if ((cand >> v) & 1) {
            u64 nxt = cand & a[v];
            cand &= ~((u64)1 << v);
            if (POP(nxt) >= k - 1) {
                out[depth] = v;
                if (find_k(a, nxt, k - 1, order, n, out, depth + 1)) return 1;
            }
        }
    }
    return 0;
}

/* ================================ exported API ================================ */

RG *rk_new(int n, const u64 *rows) {
    if (n < 1 || n > 64) return NULL;
    RG *g = (RG *)calloc(1, sizeof(RG));
    g->n = n;
    g->full = full_mask(n);
    for (int u = 0; u < n; u++) {
        g->adj[u] = rows[u] & g->full & ~((u64)1 << u);
        g->cmp[u] = ~g->adj[u] & g->full & ~((u64)1 << u);
    }
    return g;
}

void rk_free(RG *g) { free(g); }

void rk_set_rows(RG *g, const u64 *rows) {
    for (int u = 0; u < g->n; u++) {
        g->adj[u] = rows[u] & g->full & ~((u64)1 << u);
        g->cmp[u] = ~g->adj[u] & g->full & ~((u64)1 << u);
    }
}

void rk_rows(const RG *g, u64 *out) { memcpy(out, g->adj, sizeof(u64) * g->n); }

void rk_flip(RG *g, int u, int v) {
    if (u == v) return;
    u64 bu = (u64)1 << u, bv = (u64)1 << v;
    g->adj[u] ^= bv; g->adj[v] ^= bu;
    g->cmp[u] ^= bv; g->cmp[v] ^= bu;
}

int rk_has_edge(const RG *g, int u, int v) { return (int)((g->adj[u] >> v) & 1); }

/* out[0] = #K_r, out[1] = #I_s in the whole graph (each capped). */
void rk_count(const RG *g, int r, int s, long cap, long limit, long *out) {
    reset_work(limit);
    out[0] = count_k(g->adj, g->full, r, cap);
    out[1] = count_k(g->cmp, g->full, s, cap);
}

/* For pair (u,v): out[0] = #K_{r-2} in common neighbourhood (K_r through uv if uv is an
 * edge, or K_r created by adding it); out[1] = #I_{s-2} in common non-neighbourhood
 * (I_s through uv if non-edge, or created by removing it). */
void rk_pair_counts(const RG *g, const int *us, const int *vs, int np, int r, int s,
                    long cap, long limit, long *out) {
    reset_work(limit);
    for (int i = 0; i < np; i++) {
        int u = us[i], v = vs[i];
        out[2 * i] = count_k(g->adj, g->adj[u] & g->adj[v], r - 2, cap);
        out[2 * i + 1] = count_k(g->cmp, g->cmp[u] & g->cmp[v], s - 2, cap);
    }
}

/* Find one k-clique (in_complement=0) or independent k-set (=1), exploring vertices in a
 * random order derived from `seed`. Returns 1 and fills out[0..k-1], else 0. */
int rk_find(const RG *g, int in_complement, int k, u64 seed, int *out) {
    int order[64];
    int n = g->n;
    for (int i = 0; i < n; i++) order[i] = i;
    u64 st = seed * 0x9E3779B97F4A7C15ULL + 0x1234567ULL;
    if (!st) st = 88172645463325252ULL;
    for (int i = n - 1; i > 0; i--) {
        int j = (int)(xs(&st) % (u64)(i + 1));
        int t = order[i]; order[i] = order[j]; order[j] = t;
    }
    return find_k(in_complement ? g->cmp : g->adj, g->full, k, order, n, out, 0);
}

/* Stateless: count k-cliques in a row array. */
long rk_count_rows(int n, const u64 *rows, int k, long cap, long limit) {
    reset_work(limit);
    return count_k(rows, full_mask(n), k, cap);
}

/* Vertex-transitive energy of the circulant on Z_n with connection set `dmask`
 * (bit d set for 1 <= d <= n/2): #K_{r-1} in N(0) + #I_{s-1} in non-N(0). Zero iff the
 * circulant has no K_r and no I_s. */
long rk_circulant_energy(int n, u64 dmask, int r, int s, long cap, long limit) {
    if (n < 2 || n > 64) return -1;
    u64 full = full_mask(n), row0 = 0;
    for (int d = 1; d <= n / 2; d++)
        if ((dmask >> d) & 1) row0 |= ((u64)1 << d) | ((u64)1 << (n - d));
    u64 adj[64], cmp[64];
    for (int u = 0; u < n; u++) {
        adj[u] = u == 0 ? row0 : (((row0 << u) | (row0 >> (n - u))) & full);
        cmp[u] = ~adj[u] & full & ~((u64)1 << u);
    }
    reset_work(limit);
    long k = count_k(adj, adj[0], r - 1, cap);
    long i = count_k(cmp, cmp[0], s - 1, cap);
    return k + i;
}

void rk_flip_many(RG *g, const int *us, const int *vs, int np) {
    for (int i = 0; i < np; i++) rk_flip(g, us[i], vs[i]);
}

/* ---- block-circulant graphs ----
 * Vertices (i, a), i in [0,k) blocks, a in Z_m, index i*m+a. For i < j, S[i*k+j] is a bitmask
 * over Z_m: (i,a) ~ (j,b) iff (b-a) mod m is in the mask. For i == j the mask is symmetrised
 * (d and -d together) and 0 is dropped. Only the upper triangle S[i*k+j], i <= j, is read.
 * The graph has N = k*m <= 64 vertices; the first n_keep of them are kept (an induced
 * subgraph of an (r,s)-good graph is (r,s)-good, so deleting vertices is always safe). */
static u64 neg_mask(u64 mask, int m) {
    u64 out = 0;
    for (int d = 0; d < m; d++)
        if ((mask >> d) & 1) out |= (u64)1 << ((m - d) % m);
    return out;
}

static int build_bc(int k, int m, const u64 *S, int n_keep, u64 *adj, u64 *cmp) {
    int N = k * m;
    if (k < 1 || m < 2 || N > 64 || n_keep < 2 || n_keep > N) return 0;
    u64 mm = full_mask(m), keep = full_mask(n_keep);
    u64 blk[8][8];
    if (k > 8) return 0;
    for (int i = 0; i < k; i++)
        for (int j = i; j < k; j++) {
            u64 x = S[i * k + j] & mm;
            if (i == j) { x |= neg_mask(x, m); x &= ~(u64)1; blk[i][i] = x; }
            else { blk[i][j] = x; blk[j][i] = neg_mask(x, m); }
        }
    for (int i = 0; i < k; i++)
        for (int a = 0; a < m; a++) {
            int v = i * m + a;
            u64 row = 0;
            for (int j = 0; j < k; j++) {
                u64 x = blk[i][j];
                u64 rot = a ? (((x << a) | (x >> (m - a))) & mm) : x;
                row |= rot << (j * m);
            }
            row &= keep & ~((u64)1 << v);
            adj[v] = row;
        }
    for (int v = 0; v < n_keep; v++) cmp[v] = ~adj[v] & keep & ~((u64)1 << v);
    return 1;
}

/* Energy of a block-circulant candidate; 0 iff it has no K_r and no independent s-set.
 * Without deletion (n_keep == k*m) it counts K_{r-1}/I_{s-1} through one representative per
 * block (exact zero test, cheap). With deletion it counts all K_r + I_s. Returns -1 on bad
 * arguments. */
long rk_blockcirc_energy(int k, int m, const u64 *S, int n_keep, int r, int s, long cap, long limit) {
    u64 adj[64], cmp[64];
    if (!build_bc(k, m, S, n_keep, adj, cmp)) return -1;
    reset_work(limit);
    long e = 0;
    if (n_keep == k * m) {
        for (int i = 0; i < k; i++) {
            int v = i * m;
            e += count_k(adj, adj[v], r - 1, cap) + count_k(cmp, cmp[v], s - 1, cap);
            if (g_abort) break;
        }
    } else {
        u64 keep = full_mask(n_keep);
        e = count_k(adj, keep, r, cap) + count_k(cmp, keep, s, cap);
    }
    return e;
}

int rk_blockcirc_rows(int k, int m, const u64 *S, int n_keep, u64 *out) {
    u64 adj[64], cmp[64];
    if (!build_bc(k, m, S, n_keep, adj, cmp)) return 0;
    memcpy(out, adj, sizeof(u64) * n_keep);
    return 1;
}

/* List up to `max` distinct k-cliques (in_complement=0) or independent k-sets (=1). The graph
 * is relabelled by a random permutation from `seed` first, so repeated calls with different
 * seeds return different, spread-out sets. out holds max*k vertex ids (original labels).
 * Returns the number listed. Respects the node limit. */
static int list_rec(const u64 *a, u64 cand, int k, int *cur, int depth, int ktot,
                    int *out, int *cnt, int max) {
    if (k == 0) {
        memcpy(out + (long)(*cnt) * ktot, cur, sizeof(int) * ktot);
        return ++(*cnt) >= max;
    }
    if (g_limit && ++g_nodes > g_limit) { g_abort = 1; return 1; }
    u64 c = cand;
    while (c) {
        int v = CTZ(c);
        c &= c - 1;
        u64 nxt = c & a[v];
        if (POP(nxt) >= k - 1) {
            cur[depth] = v;
            if (list_rec(a, nxt, k - 1, cur, depth + 1, ktot, out, cnt, max)) return 1;
        }
    }
    return 0;
}

int rk_list(const RG *g, int in_complement, int k, int max, u64 seed, long limit, int *out) {
    int n = g->n, perm[64], inv[64];
    for (int i = 0; i < n; i++) perm[i] = i;
    u64 st = seed * 0x9E3779B97F4A7C15ULL + 0x51ED27ULL;
    if (!st) st = 88172645463325252ULL;
    for (int i = n - 1; i > 0; i--) {
        int j = (int)(xs(&st) % (u64)(i + 1));
        int t = perm[i]; perm[i] = perm[j]; perm[j] = t;
    }
    for (int i = 0; i < n; i++) inv[perm[i]] = i;     /* old label -> new label */
    const u64 *src = in_complement ? g->cmp : g->adj;
    u64 a[64];
    for (int u = 0; u < n; u++) {
        u64 row = src[u], nr = 0;
        while (row) { int v = CTZ(row); row &= row - 1; nr |= (u64)1 << inv[v]; }
        a[inv[u]] = nr;
    }
    reset_work(limit);
    int cnt = 0, cur[64];
    if (k >= 1 && max > 0) list_rec(a, g->full, k, cur, 0, k, out, &cnt, max);
    for (long i = 0; i < (long)cnt * k; i++) out[i] = perm[out[i]];
    return cnt;
}

int rk_aborted(void) { return g_abort; }

# Ramsey lower bounds: base solver and ShinkaEvolve recipe

Rebuild Yu's R(4,20) construction as an exact base solver, let Shinka evolve how the connection set is chosen, then let Shinka evolve thinning and extension to add vertices.

## Vocabulary

Each term below is used in the recipe. The examples are small graphs you can check by hand.

| Term | Plain meaning | Small example |
| --- | --- | --- |
| Circulant graph | Vertices 0 to n−1 on a circle; connect two vertices if their distance around the circle is in a chosen set S. | 5 vertices with S = {1} gives a 5-cycle: no triangle, no 3 unconnected vertices, so R(3,3) ≥ 6. |
| Vertex-transitive | Every vertex looks the same, so checking around vertex 0 checks the whole graph. | Every circulant. |
| Cayley graph | The circulant idea built on any group instead of a circle. | A circulant is the simplest Cayley graph. |
| Arithmetic mod p | Numbers 0 to p−1 with wrap-around, p a prime. | 3·5 = 15 = 2 (mod 13). |
| Primitive root | A number g whose powers g, g², g³, … visit every nonzero number mod p. | 6 is a primitive root mod 251. |
| Quadratic / quartic / quintic residues | Numbers that are a square / 4th power / 5th power of something mod p. | Squares mod 17: {1, 2, 4, 8, 9, 13, 15, 16}. |
| Paley graph | Connect i and j if i − j is a square mod p. | Paley(17) has no 4 connected and no 4 unconnected vertices, so R(4,4) ≥ 18 (and R(4,4) = 18). |
| Cyclotomic classes | For k dividing p − 1, the nonzero numbers split into k equal groups: the k-th powers H, then g·H, g²·H, and so on. | Paley is k = 2 using one class. |
| Why −1 matters | Edges must go both ways, so the connection set must contain −x whenever it contains x. This holds when −1 is a k-th power. | Mod 251, −1 is a fifth power, so every class is symmetric. |
| Residual graph | The vertices that are not neighbours of vertex 0. In a vertex-transitive graph, α = 1 + α(residual). | Yu's residual has 186 vertices. |
| BBMC | A fast exact max-clique algorithm using bitsets and branch-and-bound. Run on the complement graph, it finds the largest unconnected set. | Used for every exact α check. |
| Thinning | Deleting a few vertices so every bad unconnected set loses a member. | 313-vertex quartic graph → 259 vertices for R(4,21). |
| Extending | Adding new vertices one at a time without creating a bad pattern. | 252-vertex base → 266 vertices for R(4,21). |

## The Yu paper: R(4,20) ≥ 252

Follow it as the template for building and checking circulants, but reproduce it before trusting it. [Yu, arXiv 2608.18169](https://arxiv.org/abs/2608.18169) builds one circulant on 251 vertices in three steps.

1. **Pick the prime and the classes.** Mod 251 the fifth powers form a group of 50 numbers. With primitive root 6 this gives five classes, each closed under negation, so each becomes a set of 25 distances.
2. **Choose a subset by random search.** The connection set has 32 distances taken from two of the classes, so every vertex has degree 64. It was grown by adding random distances while vertex 0's neighbourhood stayed triangle-free, then improved with simulated annealing.
3. **Check it exactly.**
   - No K4: vertex 0's 64 neighbours contain no triangle.
   - α ≤ 19: the 186-vertex residual has no 19 unconnected vertices. A bitset branch-and-bound on 12 threads reports about 1.5 seconds.

The same graph also gives R(4,21) ≥ 252, because a graph with α = 19 has no 21 unconnected vertices either.

**Caveats before relying on it**

- The paper ships no code, adjacency list or certificate.
- One row of its class table is garbled as printed.
- Milestone 1 is that your own code rebuilds a 251-vertex graph that passes both checks.

## The base solver

The base solver is the fixed, exact part of the pipeline; Shinka never edits it. It needs the graph kernel widened from 64 to about 500 vertices, and everything else depends on that.

| Component | What it does | Cost |
| --- | --- | --- |
| Base builder | Given p and k, computes the cyclotomic classes and turns them into symmetric distance sets. | Instant (arithmetic) |
| Fast checker (circulants) | No K4: vertex 0's neighbourhood is triangle-free. α: BBMC on the residual of vertex 0. | Seconds |
| Slow checker (general graphs) | Thinned or extended graphs are no longer symmetric, so BBMC runs on the whole graph. | Slower, still exact |
| Scorer | Turns checker results into one number; only verified graphs earn points, and timeouts score zero. | Instant |

## The recipe to try with Shinka

Start with Yu-style circulant search (Level 1), then add thinning and extension on top (Level 2). Level 1 is simpler, each check takes seconds, and it is the method behind the +15 jump.

&#91;embedded content: Ramsey search pipeline · 2 evolved steps, 4 fixed parts\]

Level 1 circulants pass the fast checker; the best ones feed Level 2, and only the slow checker's verified count reaches the score.

### Level 1: evolve how the connection set is chosen

- The evolve block receives a prime p, its classes and a time budget, and returns S. This automates what Yu did by hand: which classes to combine, how to grow S, how to anneal.
- Score for a target cell (4,s): p if the graph is valid; otherwise partial credit for a smaller maximum unconnected set and fewer sets of that size.
- Primes where p − 1 has many small divisors give more class choices, for example 241 (240 = 16 · 3 · 5).

### Level 2: evolve thinning and extension

- Input: the best Level 1 graph, or one that is one step too big.
- The program deletes vertices to remove the bad unconnected sets, then adds new vertices.
- Score = vertex count of the final verified graph.
- This is how others pushed R(4,21) from 252 to 259 ([Zenodo](https://zenodo.org/records/22112873)) and then to 266 ([GitHub](https://github.com/tearsofphoenix/ramsey-lower-bounds)).

### Which cell

1. Calibrate: reproduce Yu's 251-vertex graph with the pipeline.
2. Point Level 1 at a neighbouring cell. R(4,19) at 219 looks weak next to 252, but check the latest records first, because people are working in this row this month.

## Sources

- [Yu, Ramsey number R(4,20) ≥ 252 (arXiv 2608.18169)](https://arxiv.org/abs/2608.18169)
- [Nagda, Raghavan, Thakurta, Reinforced Generation of Combinatorial Structures: Ramsey Numbers (arXiv 2603.09172)](https://arxiv.org/abs/2603.09172)
- [Thinning a quartic-residue Ramsey graph: R(4,21) ≥ 260 (Zenodo)](https://zenodo.org/records/22112873)
- [tearsofphoenix/ramsey-lower-bounds (GitHub)](https://github.com/tearsofphoenix/ramsey-lower-bounds)
- [shinka-cdes Ramsey search guide](https://optimisan.github.io/shinka-cdes-ramsey/RAMSEY_SEARCH_GUIDE.html)

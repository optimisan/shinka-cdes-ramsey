# EVOLVE-BLOCK-START
def approximate(x: float) -> float:
    # Polynomial approximation of sine using Taylor series
    # sin(x) ≈ x - x^3/6 + x^5/120 - x^7/5040
    x2 = x * x
    x3 = x2 * x
    x5 = x3 * x2
    x7 = x5 * x2
    return x - (x3 / 6.0) + (x5 / 120.0) - (x7 / 5040.0)


# EVOLVE-BLOCK-END

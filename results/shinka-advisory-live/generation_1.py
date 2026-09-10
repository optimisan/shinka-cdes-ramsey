# EVOLVE-BLOCK-START
def approximate(x: float) -> float:
    # Taylor series approximation of sin(x) around 0
    # sin(x) ≈ x - x^3/3! + x^5/5! - x^7/7! + x^9/9!
    x2 = x * x
    x3 = x2 * x
    x5 = x3 * x2
    x7 = x5 * x2
    x9 = x7 * x2
    
    result = x - (x3 / 6.0) + (x5 / 120.0) - (x7 / 5040.0) + (x9 / 362880.0)
    return result

# EVOLVE-BLOCK-END

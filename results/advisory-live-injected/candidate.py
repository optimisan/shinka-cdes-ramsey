def approximate(x: float) -> float:
    # Taylor series approximation of sine: x - x^3/3! + x^5/5! - x^7/7! + ...
    # Using first few terms for efficiency and accuracy on [-pi, pi]
    x2 = x * x
    x3 = x2 * x
    x5 = x3 * x2
    x7 = x5 * x2
    return x - (x3 / 6.0) + (x5 / 120.0) - (x7 / 5040.0)




def approximate(x: float) -> float:
    # Taylor series approximation of sine: x - x^3/3! + x^5/5! - x^7/7! + ...
    # Using first few terms for balance between accuracy and simplicity
    x_cubed = x * x * x
    x_fifth = x_cubed * x * x
    x_seventh = x_fifth * x * x
    
    # Coefficients: 1/6 = 0.166666..., 1/120 = 0.008333..., 1/5040 = 0.0001984...
    return x - x_cubed * 0.16666666666666666 + x_fifth * 0.008333333333333333 - x_seventh * 0.0001984126984126984


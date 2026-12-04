"""Deterministic three-point stencil with periodic boundaries."""

from hashlib import sha256

STEPS = 500
SMOKE_STEPS = 12
SMOKE_SIZE = 4_097


def initial_grid(size):
    pattern = bytes(sha256(f"stencil:{i}".encode()).digest()[0] for i in range(4096))
    repetitions, rest = divmod(size, len(pattern))
    return bytearray(pattern * repetitions + pattern[:rest])


def step_local(source, left, right):
    """Update a slice using the two externally supplied ghost cells."""
    output = bytearray(len(source))
    for i in range(len(source) - 1):
        center = source[i]
        output[i] = (left + 2 * center + source[i + 1]) >> 2
        left = center
    output[-1] = (left + 2 * source[-1] + right) >> 2
    return output


def run_serial(size, steps):
    grid = initial_grid(size)
    for _ in range(steps):
        grid = step_local(grid, grid[-1], grid[0])
    return grid

import inspect
from datetime import UTC, datetime, timedelta

import numpy as np


def now() -> datetime:
    """The current UTC time, without a timezone like every other time in the project."""
    return datetime.now(UTC).replace(tzinfo=None)


def visualise_intersections(A: list[list[int]], B: list[list[int]]) -> None:
    """
    Visualizes the intersections of two sets of intervals on a number line.

    Parameters:
        A (List[List[int]]): A list of intervals, where each interval is represented as a list of
            two integers [start, stop].
        B (List[List[int]]): A list of intervals, where each interval is represented as a list of
            two integers [start, stop].

    Returns:
        None: This function displays a plot showing the intervals of A, B, and their overlaps.
    """

    from matplotlib import pyplot as plt  # development only, so the server does not need it

    # Get the names of the variables passed to the function
    frame = inspect.currentframe().f_back
    arg_info = inspect.getargvalues(frame)

    # Extract the variable names for A and B
    A_name = [name for name, value in arg_info.locals.items() if value is A][0]
    B_name = [name for name, value in arg_info.locals.items() if value is B][0]

    _, ax = plt.subplots(figsize=(8, 2))

    # Plot ranges for A
    for i, (start, stop) in enumerate(A):
        ax.plot([start, stop], [1, 1], color="blue", lw=6, label=A_name if i == 0 else "")

    # Plot ranges for B
    for i, (start, stop) in enumerate(B):
        ax.plot([start, stop], [2, 2], color="red", lw=6, label=B_name if i == 0 else "")

    # Mark overlap
    overlap_ranges = []
    for start_A, stop_A in A:
        for start_B, stop_B in B:
            overlap_start = max(start_A, start_B)
            overlap_stop = min(stop_A, stop_B)
            if overlap_start <= overlap_stop:  # There's an overlap
                overlap_ranges.append([overlap_start, overlap_stop])
                ax.plot(
                    [overlap_start, overlap_stop],
                    [1.5, 1.5],
                    color="green",
                    lw=6,
                    label="Overlap" if len(overlap_ranges) == 1 else "",
                )

    # Customize the plot
    ax.set_yticks([1, 1.5, 2])
    ax.set_yticklabels([A_name, "Overlap", B_name])
    ax.set_xlabel("Number Line")
    ax.legend()
    ax.grid(True, axis="x")

    plt.show()


def interval_intersection(A: list[list[float]], B: list[list[float]]) -> np.ndarray:
    """
    Computes the intersection of two sets of intervals.

    Parameters:
        A (List[List[float]]): A list of intervals, where each interval is represented as a list of
            two integers [start, stop].
        B (List[List[float]]): A list of intervals, where each interval is represented as a list of
            two integers [start, stop].

    Returns:
        np.ndarray: An array of intervals that represent the intersections between A and B.
                    If there are no intersections, returns an empty array.
    """
    A = sorted(A, key=lambda x: x[0])
    B = sorted(B, key=lambda x: x[0])

    i, j = 0, 0
    result = []

    while i < len(A) and j < len(B):
        a_start, a_end = A[i]
        b_start, b_end = B[j]

        if (
            a_start <= b_end
            and b_start <= a_end
            and max(a_start, b_start) != min(a_end, b_end)  # Infinitesimal overlap handling
        ):  # Overlapping intervals
            result.append([max(a_start, b_start), min(a_end, b_end)])

        if a_end <= b_end:
            i += 1
        else:
            j += 1

    return np.array(result)


def merge_intervals(intervals: list) -> list:
    """Join overlapping or touching intervals so that no time is counted twice."""
    merged = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def fraction_covered(intervals: list, start: datetime, end: datetime) -> float:
    """Fraction (0 to 1) of start -> end covered by any number of intervals."""
    covered = interval_intersection(merge_intervals(intervals), [[start, end]])
    return sum((b - a for a, b in covered), timedelta(0)) / (end - start)

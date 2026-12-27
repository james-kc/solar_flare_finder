import unittest

import numpy as np

from solar_flare_finder.core.utils import interval_intersection


class TestIntervalIntersection(unittest.TestCase):
    """
    Unit tests for the interval_intersection function.
    """

    def test_overlapping_intervals(self):
        """
        Test case for overlapping intervals.
        """
        A = [[1, 3], [5, 9], [12, 15]]
        B = [[2, 6], [8, 10], [14, 18]]
        result = interval_intersection(A, B)
        expected = np.array([[2, 3], [5, 6], [8, 9], [14, 15]])
        np.testing.assert_array_equal(result, expected)

    def test_non_overlapping_intervals(self):
        """
        Test case for non-overlapping intervals.
        """
        A = [[1, 2], [5, 7]]
        B = [[3, 4], [8, 10]]
        result = interval_intersection(A, B)
        expected = np.array([])  # No intersections
        np.testing.assert_array_equal(result, expected)

    def test_one_list_empty(self):
        """
        Test case when one list of intervals is empty.
        """
        A = [[1, 2], [5, 7]]
        B = []
        result = interval_intersection(A, B)
        expected = np.array([])  # No intersections since B is empty
        np.testing.assert_array_equal(result, expected)

    def test_both_lists_empty(self):
        """
        Test case when both lists of intervals are empty.
        """
        A = []
        B = []
        result = interval_intersection(A, B)
        expected = np.array([])  # No intersections since both are empty
        np.testing.assert_array_equal(result, expected)

    def test_enclosing_intervals(self):
        """
        Test case for intervals where one interval encloses others.
        """
        A = [[1, 10]]
        B = [[2, 5], [6, 9]]
        result = interval_intersection(A, B)
        expected = np.array([[2, 5], [6, 9]])
        np.testing.assert_array_equal(result, expected)

    def test_unordered_intervals(self):
        """
        Test case for unordered intervals.
        """
        A = [[1, 10]]
        B = [[6, 9], [2, 5]]
        result = interval_intersection(A, B)
        expected = np.array([[2, 5], [6, 9]])
        np.testing.assert_array_equal(result, expected)

    def test_infinitesimal_overlap(self):
        """
        Test case for intervals where an end value equals a start value.
        """
        A = [[1, 2]]
        B = [[2, 3]]
        result = interval_intersection(A, B)
        expected = np.array([])
        np.testing.assert_array_equal(result, expected)

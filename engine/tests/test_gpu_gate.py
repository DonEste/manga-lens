"""The rule that decides whether the GPU tests run (pytest ``--gpu`` is handled by conftest.py)."""
import unittest

from tests.gpu import gpu_tests_enabled


class TestGpuGate(unittest.TestCase):
    def test_off_by_default_under_unittest(self):
        self.assertFalse(gpu_tests_enabled({}, {}))

    def test_the_environment_variable_enables_them_under_unittest(self):
        self.assertTrue(gpu_tests_enabled({"MANGA_LENS_GPU_TESTS": "1"}, {}))
        self.assertFalse(gpu_tests_enabled({"MANGA_LENS_GPU_TESTS": "0"}, {}))

    def test_under_pytest_collection_is_left_to_the_conftest_marker(self):
        self.assertTrue(gpu_tests_enabled({}, {"pytest": object()}))


if __name__ == "__main__":
    unittest.main()

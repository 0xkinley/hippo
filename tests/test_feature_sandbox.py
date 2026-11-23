import unittest

from evolab import feature_sandbox

COLUMNS = ["age", "glucose", "bmi"]
STATS = [{"name": "age", "mean": 50, "std": 10, "missing": 0.05, "min": 20},
         {"name": "glucose", "mean": 120, "std": 30, "missing": 0.1, "min": 50},
         {"name": "bmi", "mean": 30, "std": 6, "missing": 0.0, "min": 15}]
VALID = '''def make_features(X, columns):
    glucose = X[:, columns.index("glucose")]
    bmi = X[:, columns.index("bmi")]
    return np.column_stack([glucose * bmi, np.log1p(glucose)])'''


class FeatureSandboxTests(unittest.TestCase):
    def test_valid_feature_passes_every_check(self):
        report = feature_sandbox.check(VALID, COLUMNS, STATS)
        self.assertTrue(report["ok"], report["error"])
        self.assertEqual(report["columns"], 2)
        self.assertTrue(any("row-independent" in item for item in report["checks"]))

    def test_unsafe_or_cheating_code_is_rejected(self):
        attacks = {
            "import": ("import os\ndef make_features(X, columns):\n    return X[:, :1]", "exactly one function"),
            "inner import": ("def make_features(X, columns):\n    import os\n    return X[:, :1]", "isn't allowed"),
            "dunder": ("def make_features(X, columns):\n    return X.__class__", "underscore"),
            "open": ("def make_features(X, columns):\n    open('/etc/passwd')\n    return X[:, :1]", "Calling 'open'"),
            "getattr": ("def make_features(X, columns):\n    return getattr(np, 'load')", "Calling 'getattr'"),
            "ctypes": ("def make_features(X, columns):\n    return np.ctypeslib", "allowed NumPy"),
            "np.load": ("def make_features(X, columns):\n    return np.load('x.npy')", "allowed NumPy"),
            "loop": ("def make_features(X, columns):\n    for i in [1]:\n        pass\n    return X[:, :1]", "isn't allowed"),
            "comprehension": ("def make_features(X, columns):\n    return np.column_stack([X[:, i] for i in [0]])", "isn't allowed"),
            "power": ("def make_features(X, columns):\n    a = 10 ** 10 ** 10\n    return X[:, :1]", "**"),
            "too many columns": ("def make_features(X, columns):\n    return np.column_stack([X, X])", "1 to 5 columns"),
            "uses other rows": ("def make_features(X, columns):\n    return X[:, :1] - np.nanmean(X[:, :1])", "depend only on that row"),
            "constant": ("def make_features(X, columns):\n    return np.zeros_like(X[:, :1])", "constant"),
            "wrong signature": ("def make_features(X, y, columns):\n    return X[:, :1]", "make_features(X, columns)"),
        }
        for name, (code, message) in attacks.items():
            with self.subTest(name):
                report = feature_sandbox.check(code, COLUMNS, STATS)
                self.assertFalse(report["ok"])
                self.assertIn(message, report["error"])


if __name__ == "__main__":
    unittest.main()

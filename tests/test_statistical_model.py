"""Synthetic oracles for fitted transformations and probabilities."""

import json
import math
from random import Random
import unittest

from marketmind_dashboard.models import DataError
from marketmind_dashboard.statistical_model import LogisticModel, fit


class StatisticalModelTest(unittest.TestCase):
    def test_constant_feature_uses_unpenalized_intercept(self):
        model = fit([[7], [7], [None], [7]], [0, 0, 0, 1], 40)
        self.assertEqual(model.means, (7.0,))
        self.assertEqual(model.scales, (1.0,))
        self.assertEqual(model.coefficients, (0.0,))
        self.assertAlmostEqual(model.predict([7]), 0.25)

    def test_symmetric_fit_matches_regularized_score_equation(self):
        model = fit([[-1], [1]], [0, 1], 0.1)
        coefficient = model.coefficients[0]
        self.assertAlmostEqual(model.intercept, 0.0)
        self.assertAlmostEqual(0.1 * coefficient, 1 / (1 + math.exp(coefficient)), places=8)
        self.assertAlmostEqual(model.predict([-1]) + model.predict([1]), 1.0)
        stronger_penalty = fit([[-1], [1]], [0, 1], 1.0)
        self.assertLess(stronger_penalty.coefficients[0], coefficient)

    def test_train_only_imputation_scaling_and_artifact(self):
        rows, labels = [[2, 0], [None, 1], [4, 2], [6, 3]], [0, 0, 1, 1]
        model = fit(rows, labels, 0.1)
        self.assertAlmostEqual(model.means[0], 4)
        self.assertAlmostEqual(model.scales[0], math.sqrt(2))
        self.assertEqual(model.predict([None, 1]), model.predict([4, 1]))
        before = model.to_dict()
        model.predict([100, -999])
        self.assertEqual(model.to_dict(), before)
        restored = LogisticModel.from_dict(json.loads(json.dumps(before)))
        self.assertEqual(restored, model)
        self.assertEqual(restored.predict([None, 1]), model.predict([None, 1]))
        self.assertEqual(fit(rows, labels, 0.1), model)

    def test_fit_converges_when_final_loss_change_is_below_float_precision(self):
        generator = Random(902)
        rows, labels = [], []
        for index in range(3690):
            leading = generator.gauss(0, 1)
            rolling = [generator.gauss(0, 1) for _ in range(4)]
            target = 1 / (1 + math.exp(-leading - 0.08 * rolling[0]))
            labels.append(int(generator.random() < target))
            rows.append([leading, *[value if index % 32 else None for value in rolling]])
        model = fit(rows, labels, 1.0)
        self.assertLess(model.predict([-1, 0, 0, 0, 0]), model.predict([1, 0, 0, 0, 0]))

    def test_invalid_fit_and_prediction(self):
        invalid = [
            ([], [], 0.1),
            ([[1], [2]], [0], 0.1),
            ([[1], [2]], [1, 1], 0.1),
            ([[1], [2]], [False, 1], 0.1),
            ([[1], [2]], [0, 1], 0),
            ([[1], [2]], [0, 1], math.inf),
            ([[None], [None]], [0, 1], 0.1),
            ([[1], [math.nan]], [0, 1], 0.1),
            ([[1], [2, 3]], [0, 1], 0.1),
        ]
        for rows, labels, penalty in invalid:
            with self.subTest(rows=rows, labels=labels, penalty=penalty), self.assertRaises(DataError):
                fit(rows, labels, penalty)
        model = fit([[1], [2]], [0, 1], 0.1)
        with self.assertRaises(DataError):
            model.predict([1, 2])
        with self.assertRaises(DataError):
            model.predict([math.inf])
        with self.assertRaises(DataError):
            LogisticModel.from_dict({**model.to_dict(), "scales": [0]})

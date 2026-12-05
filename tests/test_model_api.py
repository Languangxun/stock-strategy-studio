from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pandas as pd

from core.model_api import BaseModel, ModelContext
from core.params import ModelMeta
from models import registry
from models.registry import (
    ARTIFACT_DIR,
    create_model,
    get_model_meta,
    register_model,
)


class _DummyModel(BaseModel):
    """测试用最小模型：20 日动量映射为 0~1 分数，无任何外部文件。"""

    meta = ModelMeta(
        slug="dummy_test_model",
        name="测试模型",
        version="1.0",
        description="单元测试专用动量示例",
        adjust="qfq",
    )

    def predict(self, bars: pd.DataFrame, params: dict, context: ModelContext) -> pd.DataFrame:
        import numpy as np

        close = bars["close"].astype(float)
        score = (1.0 / (1.0 + np.exp(-close.pct_change(20) * 20))).fillna(0.5)
        return pd.DataFrame(
            {
                "date": pd.to_datetime(bars["date"]).dt.normalize(),
                "score": score,
                "reason": [f"动量分 {v:.3f}" for v in score],
            }
        )


class ModelApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bars = pd.read_csv(
            Path(__file__).resolve().parent.parent / "sample_data" / "sz000001_qfq.csv"
        )

    def test_register_and_create(self):
        register_model(_DummyModel)
        try:
            meta = get_model_meta("dummy_test_model")
            self.assertIsNotNone(meta)
            self.assertEqual(meta.adjust, "qfq")
            model = create_model("dummy_test_model")
            self.assertTrue(model.available())
            self.assertEqual(model.artifact_dir, ARTIFACT_DIR / "dummy_test_model")
            pred = model.predict(self.bars, {}, ModelContext())
            self.assertFalse(pred.empty)
            self.assertEqual(set(pred.columns), {"date", "score", "reason"})
            self.assertTrue(pred["score"].between(0, 1).all())
            self.assertEqual(len(pred), len(self.bars))
        finally:
            registry._REGISTRY.pop("dummy_test_model", None)

    def test_unknown_slug_raises(self):
        with self.assertRaises(KeyError):
            create_model("no_such_model_slug")

    def test_plugin_discovery_and_error_isolation(self):
        """插件目录自动发现：坏插件只记录错误，不影响好插件加载。"""
        saved_dir = registry.PLUGIN_DIR
        saved_loaded = registry._LOADED
        saved_errors = list(registry.LOAD_ERRORS)
        saved_registry = dict(registry._REGISTRY)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                plugin_dir = Path(tmp)
                (plugin_dir / "good_plugin.py").write_text(
                    "from core.model_api import BaseModel\n"
                    "from core.params import ModelMeta\n"
                    "from models.registry import register_model\n"
                    "import pandas as pd\n"
                    "\n"
                    "@register_model\n"
                    "class GoodPluginModel(BaseModel):\n"
                    "    meta = ModelMeta(slug='good_plugin_model', name='好插件', adjust='qfq')\n"
                    "    def predict(self, bars, params, context):\n"
                    "        return pd.DataFrame({'date': bars['date'], 'score': 0.5})\n",
                    encoding="utf-8",
                )
                (plugin_dir / "bad_plugin.py").write_text(
                    "raise RuntimeError('故意损坏的插件')\n", encoding="utf-8"
                )
                registry.PLUGIN_DIR = plugin_dir
                registry._LOADED = False
                registry.LOAD_ERRORS.clear()
                registry._REGISTRY.clear()
                registry.ensure_loaded()
                self.assertIsNotNone(get_model_meta("good_plugin_model"))
                self.assertTrue(any("bad_plugin.py" in e for e in registry.LOAD_ERRORS))
        finally:
            registry.PLUGIN_DIR = saved_dir
            registry._LOADED = saved_loaded
            registry.LOAD_ERRORS[:] = saved_errors
            registry._REGISTRY.clear()
            registry._REGISTRY.update(saved_registry)


if __name__ == "__main__":
    unittest.main()

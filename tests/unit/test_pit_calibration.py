import numpy as np
import polars as pl

from pitwall.models.pit.lightgbm_pit import PitHazardLightGBM


def test_up_weighted_training_still_gives_the_real_rate():
    rng = np.random.default_rng(0)
    frame = pl.DataFrame(
        {"noise": rng.normal(size=4000), "pit_in_next_3": (rng.random(4000) < 0.05).astype(int)}
    )
    model = PitHazardLightGBM(params={"n_estimators": 20, "num_leaves": 4})
    model.fit(frame, None, feature_cols=["noise"])
    assert abs(model.predict_proba(frame).mean() - frame["pit_in_next_3"].mean()) < 0.02

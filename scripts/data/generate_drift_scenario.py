import os
import argparse
import numpy as np
import pandas as pd


def generate_scenario(scenario: str, output_path: str | None = None, seed: int = 42) -> str:
    base_path = "data/processed/current.csv"
    if not os.path.exists(base_path):
        raise FileNotFoundError("Base production split missing. Run generate_dataset.py first.")

    df = pd.read_csv(base_path)

    if scenario == "no_drift":
        pass
    elif scenario == "covariate_drift":
        # Shift input feature distributions (covariate shift)
        for col in ["feature_0", "feature_1", "feature_2", "feature_3", "feature_4"]:
            df[col] = df[col] + 1.8
    elif scenario == "concept_drift":
        # Keep X distribution intact, but invert relationship X -> Y on a major segment
        shift_mask = (df["feature_0"] > 0.0)
        df.loc[shift_mask, "target"] = 1 - df.loc[shift_mask, "target"]
    elif scenario == "unlabeled_window":
        # Simulate delayed labels in production (target column set to NaN)
        df["target"] = np.nan
    elif scenario == "small_sample":
        # Insufficient window size (< 100 rows)
        df = df.iloc[:30].copy()
    else:
        raise ValueError(f"Unknown scenario: {scenario}")

    os.makedirs("data/simulation", exist_ok=True)
    out = output_path or f"data/simulation/{scenario}.csv"
    df.to_csv(out, index=False)
    print(f"Generated drift scenario '{scenario}' ({len(df)} rows) -> {out}")
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate reproducible drift test scenarios")
    parser.add_argument(
        "--scenario",
        required=True,
        choices=["no_drift", "covariate_drift", "concept_drift", "unlabeled_window", "small_sample"]
    )
    parser.add_argument("--output", default=None)
    args = parser.parse_args()
    generate_scenario(args.scenario, args.output)

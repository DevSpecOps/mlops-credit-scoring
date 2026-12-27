"""DVC entrypoint for deterministic training with a tracked params.yaml seed."""

import argparse

from scripts.model_training.train_nn import train


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the DVC-tracked credit scoring training stage")
    parser.add_argument("--seed", type=int, default=42, help="Seed stored in params.yaml")
    args = parser.parse_args()
    train(seed=args.seed)


if __name__ == "__main__":
    main()

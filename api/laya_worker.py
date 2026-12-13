"""Run Laya outside the assessment API's process."""
import json
import os
import sys
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch


REVISION = "246177e5cb70334c9831c0730864a93c836aac8f"


def model_reference():
    return os.getenv("LAYA_MODEL", "convaiinnovations/laya")


def main():
    try:
        # On the hosted Linux runner, let the OS reclaim the grader before the API.
        Path("/proc/self/oom_score_adj").write_text("750")
    except OSError:
        pass
    with redirect_stdout(sys.stderr):
        import laya
        import torch
        from laya.common import DecisionModel

        torch.set_num_threads(1)
        load_state_dict = DecisionModel.load_state_dict

        def load_checkpoint(model, weights, *, strict=True):
            # Keep the checkpoint's storage and precision. Laya's default loader
            # copies the half-precision tensors into a second, float32 model.
            return load_state_dict(model, weights, strict=strict, assign=True)

        # Scope this compatibility adapter to Laya 0.5.1's loader in this worker.
        checkpoint = model_reference()
        if not os.getenv("LAYA_MODEL"):
            from huggingface_hub import snapshot_download
            checkpoint = snapshot_download(checkpoint, revision=REVISION, local_files_only=True,
                                           allow_patterns=["rl_agent_config.json", "model.safetensors", "tokenizer/*", "encoder/*"])
        with patch.object(DecisionModel, "load_state_dict", load_checkpoint):
            agent = laya.Agent(checkpoint, device="cpu", vegaml=False)

        class FloatWeight(torch.nn.Module):
            def forward(self, weight):
                return weight.float()

        # The hosted CPU computes float32 faster than float16. Convert weights
        # on access so scoring uses float32 without retaining a full second model.
        for layer in list(agent.model.modules()):
            for name, weight in list(layer.named_parameters(recurse=False)):
                if weight.is_floating_point() and weight.dtype != torch.float32:
                    torch.nn.utils.parametrize.register_parametrization(
                        layer, name, FloatWeight(), unsafe=True,
                    )
    for line in sys.stdin:
        state, questions = json.loads(line)
        with redirect_stdout(sys.stderr):
            answers = agent.predict(state, questions)["answers"]
        print(json.dumps(answers), flush=True)
        del state, questions, answers, line


if __name__ == "__main__":
    main()

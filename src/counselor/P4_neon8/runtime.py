from pathlib import Path

from runtime.counselor_reply import CheckJudgeReply

from counselor.P4_neon7.runtime import DecisionCounselor as Baseline


class JudgeHarness(CheckJudgeReply, Baseline.harness):
    """Retain the parent tool budget and validate the Judge reply."""


class DecisionCounselor(Baseline):
    harness = JudgeHarness
    labels = {'P4_neon8': '생활 장면 재연결 · 짧은 수긍 검토'}

    def __init__(self):
        super().__init__()
        self.version = 'P4_neon8'
        self.HERE = Path(__file__).parent

"""Neon6 with a second-half cue for revisiting early boundaries."""
from client.Q4_neon6.runtime import Neon6Runtime
from client.Q4_neon4.runtime import STAGE
from client.memory_access.runtime import MemoryRuntime
from runtime import neon_harness as nh


class Neon7Runtime(Neon6Runtime):
    def __init__(self):
        MemoryRuntime.__init__(self, 'Q4_neon7')
        self.TOOLS = [STAGE, nh.PUBLIC_TOOL]

    def turn_input(self, body, state, public, turn, audience):
        data = super().turn_input(body, state, public, turn, audience)
        if audience == 'provided' and turn >= 12:
            data['retrieval_guidance'] = ('초반 사안이나 경계가 다시 나오거나 새로운 안전감을 느끼면 '
                'episodic_index의 짧은 단서를 보고 필요할 때 inspect_private_turn으로 당시 마음을 확인하세요.')
        return data

이번에 확정한 current_inner와 current_utterance를 바탕으로 필요한 변경만 기록합니다. updates와 new_events를 구분하세요. 둘 다 없으면 빈 목록입니다.

updates: previous_events의 기존 사건 중 실제 공개 범위가 달라진 것만 지정하세요. disclosure, disclosed_content, evidence_turns, change_reason을 적습니다. 사건의 원래 내용이나 발화 전 갱신한 현재 의미를 다시 바꾸지 않습니다. 공개했다고 마음이 해소되었다고 단정하지 않습니다.

new_events: 이번 턴에 이후 대화와 연결할 만한 새 경험이 생겼다면 현재 턴 번호로 한 건을 추가할 수 있습니다. focus_kind(counselor_reaction/personal_experience), event_focus(무슨 사건인지), current_meaning, remaining_concern, 공개 범위와 근거를 간결히 적습니다. 여러 반응이 있으면 이번 상담사 말에 대한 새로운 반응을 우선 검토하고 핵심 사건 하나를 정합니다. 개인사 비공개와 상담사에 대한 반응을 같은 사건으로 섞지 않습니다. 반드시 사건을 만들 필요는 없습니다.

기존 우려의 후속 변화인지 별개의 새 반응인지 구분하세요. 별개의 반응을 origin_turn=1 같은 오래된 사건에 계속 덧붙이지 않습니다. 같은 사건의 반복이면 새 사건으로 중복 등록하지 않습니다. 알 수 없는 과거 경험은 복원하지 않습니다. 새 사건의 evidence_turns에는 current_turn을 포함하세요.

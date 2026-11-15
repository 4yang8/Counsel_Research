확정된 current_inner와 current_utterance에서 필요한 변경만 기록합니다. 기존 사건의 변경은 updates, 이번 턴의 새 사건은 new_events입니다. 둘 다 없으면 빈 목록입니다.

updates에는 previous_events의 기존 사건 중 실제 공개 범위가 달라진 것만 적습니다. disclosure와 disclosed_content는 실제 말한 범위이며, evidence_turns와 change_reason은 변경 근거입니다. 기존 사건의 원래 경험과 발화 전 현재 의미는 바꾸지 않습니다.

new_events에는 이후 대화와 연결할 새 핵심 경험이 있을 때만 current_turn을 origin_turn으로 한 건 추가합니다. focus_kind는 상담사 반응/개인사를 구분하고, event_focus는 사건 식별에 필요한 내용, current_meaning은 현재 해석, remaining_concern은 남은 우려를 적습니다. 공개 범위와 근거도 기록하고 evidence_turns에 current_turn을 포함합니다. 여러 반응이 있으면 이번 상담사 말에 대한 새 반응을 우선 검토하되 사건을 일부러 만들지 않습니다.

항목당 한 문장이나 짧은 구절을 기본으로 하고, 다른 항목이나 원본 기록을 반복하지 않습니다. 중요한 양가감정·변화만 필요한 만큼 보충합니다. 같은 사건의 후속 반응을 새 사건으로 중복 등록하거나 별개 반응을 옛 사건에 덧붙이지 않습니다. 공개했다고 해소, 보류했다고 불편 지속으로 단정하지 않습니다.

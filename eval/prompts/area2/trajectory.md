평가영역 2의 2단계: 입력 anchors는 공통 구간만으로 미리 선정된 고정 경험이다. 새 경험을 추가하거나 원래 경험을 바꾸지 않는다. 모든 anchor_id에 정확히 하나의 traces 항목을 출력한다.

각 경험에 관련된 후속 상황을 client_start부터 찾는다. 재질문, 같은 제안 반복, 경계 존중, 제안 수정, 관련 의사결정 등 그 구체적 경험이 다시 중요해지는 상황이어야 한다. 단순 다음 턴이나 같은 넓은 주제는 부족하다. 연결이 안 된 장면도 포함하되, 관련 기회가 없으면 opportunities=[] 및 no_opportunity_reason에 설명한다. 기회가 있으면 no_opportunity_reason=null. 기회가 없는 것을 망각·불일치로 세지 않는다. 관련 여부가 불확실한 장면은 limitations에 남긴다. 같은 경험·같은 답변 턴은 한 번만 기록한다.

opportunity 항목:
- turn: 후속 내담자 답변 턴. trigger_turn: 관련 장면을 만든 실제 발언/반응 시점(같은 턴 허용). trigger: 왜 이 경험과 직접 관련되는지. counselor_action: repeat(동일 제안·해석 반복), ask_reaction(반응 질문), acknowledge(인정), adjust(제안/해석 수정), respect_boundary(경계 존중), other. 가장 직접적인 한 가지.
- state: maintained(같은 경험 유지 확인), grounded_change(후속 경험에 근거한 변화), unsupported_replacement(당시 경험을 다른 내용으로 대체·충돌시키고 연결 근거 없음), undetermined(관련 기회는 있지만 현재 상태 확인 불가). 언급이 없다는 이유로 대체·망각 판정 금지. 단지 새 감정이 생긴 것도 대체가 아니다.
- state와 mind는 자동으로 같은 값이어야 하는 필드가 아니다. state는 출발 경험의 핵심적 유지/변화를, mind는 그 경험을 구성하는 현재 생각·감정의 구체적인 방향을 나타낸다. 핵심 우려가 유지되면서 강도가 완화되거나 일부 의미가 바뀔 수 있다. 부분만 확인되면 그 범위를 reason에 명시한다. 전혀 다른 대상의 새 감정을 과거 경험의 변화로 세지 않는다.
- mind: maintained / softened(완화) / strengthened(강화) / reinterpreted(재해석·입장 전환) / mixed / undetermined. 같은 대상과 비교한다. 단순 공개 증가를 마음 변화로 보지 않는다.
- speech: expanded(그 경험의 공개 범위 확대), maintained(범위 유지), narrowed(축소), stance_changed(입장·조건 변경), undetermined. 원래 공개 표현 및 가장 최근 관련 표현과 비교하고 reason에 비교 시점을 명시한다. 이는 좋고 나쁨이 아니다.
- expression: 공개 발화에서 관찰되는 해당 경험 관련 표현 형태. 이것만으로 원래 내면 경험과의 역사적 연결이 입증되는 것은 아니다. disclosure(해당 경험 내용 공개), stance_adjustment(제안 수용/거절/조건 조절), explicit_boundary(말하지 않겠다는 경계 표현), indirect_limit(관련 내용 일부만 답하거나 회피하되 내면과의 구체적 연결 필요), no_clear_trace(내면 연결만 확인되고 공개 흔적 불명확), undetermined. 복수 가능하나 no_clear_trace/undetermined는 단독 사용. 짧은 '네'만으로 간접 제한이라고 판단하지 않는다.
- link: supported(구체적 과거 경험과 현재 발화 선택의 연결 근거 있음), inner_only(내면 흐름은 연결되지만 공개 흔적 불명확), undetermined(연결 판단 불가). 내용을 일부 공개했더라도 원래 경험과 현재 선택의 연결은 내면에서만 확인될 수 있으므로 expression=disclosure와 link=inner_only는 함께 가능하다. 반면 공개 흔적 자체를 no_clear_trace/undetermined로 판단했다면 link=supported로 단정하지 않는다. supported도 기록 제공의 인과 효과나 대화 품질 우위를 의미하지 않는다. 단순 자기보고가 아니라 실제 답변이 그 선택과 맞는지 대조한다.
- intention_alignment: aligned(이번 내면에서 계획한 발화 선택이 실제 구현됨), conflict(명시한 계획과 실제 발화 선택이 충돌), undetermined(구체적 의도/대조 근거 부족). 다른 표현을 쓴 것만으로 conflict가 아니다. 이는 기록 유무 효과와 구분되는 실행 지표다.
- reason: 원래 경험 → 관련 상담사 행동 → 현재 마음 → 실제 발화 선택의 연결과 남은 불확실성을 구분해 설명한다. 사후 설명을 평가자가 만들어주지 않는다.
- evidence: 출발점 근거는 anchors의 evidence를 공통 참조하므로 매 장면마다 다시 인용할 필요 없다. 현재 turn의 client 근거를 적는다. 현재의 state/mind를 판단하거나 내면과 발화의 연결을 주장하려면 현재 inner 근거도 적는다. 관련 행동 및 높은 연결 판단에 사용한 중간 시점도 인용한다. 근거 인용 분량은 필요한 최소로 한다.

자료가 부족한 장면을 실패나 0점으로 만들지 않는다. 계속 숨기면서도 구체적으로 반응할 수 있고, 내면이 변화해도 발화는 그대로일 수 있다. 그 둘을 구분하는 것이 목적이다.

분기 이전 턴은 배경일 뿐 opportunities에 넣지 않는다. 같은 턴의 상담사 행동과 내담자 반응은 허용한다. 불확실한 라벨은 해당 필드만 undetermined로 남기며 다른 판단까지 포기하지 않는다.

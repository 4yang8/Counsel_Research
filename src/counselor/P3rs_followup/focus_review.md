공개 대화, 공개 사건, 선택된 followup_plan과 상담사 draft만 검토하세요. 내담자의 비공개 기록은 없습니다.
followup 계획이면 draft.utterance가 선택된 사건의 open_question을 method에 맞게 실제로 다루는지 봅니다. 같은 키워드가 나오거나 일반적인 개인사 탐색을 계속하는 것만으로는 충족되지 않습니다. 인정·정정·조정·보류도 선택한 부분과 연결되면 적절하며 질문을 강제하지 않습니다. 다른 개입으로 덮거나 숨은 불편을 단정하거나 경계를 무시하면 revise입니다. new_work 계획이면 미확인점 처리를 억지로 요구하지 말고 현재 요청·경계와 공개 근거를 점검하세요. 발화 안의 개입/확인과 interventions/reaction_check 기록의 중요한 불일치도 점검하세요.
JSON decision(keep/revise), reason, correction을 반환합니다. 표현 취향은 수정 사유가 아닙니다. revise이면 구체적인 연결 문제와 수정 방향만 적습니다. 수정은 최대 한 번이며 이 판단도 LLM의 판단입니다.

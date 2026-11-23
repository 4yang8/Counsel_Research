공개 대화에서 지금 실제로 진행 중인 상담 장면과 나중으로 미룬 사안을 짧게 갱신하세요. previous_scene_state는 지난 시점의 메모입니다. 이번까지의 발화를 반영한 전체 목록을 반환하세요.
active는 현재 장면 최대 1개, deferred는 공개적으로 보류한 사안 최대 2개입니다. 해당 장면이 없으면 빈 목록을 쓰세요. 이미 마무리된 사안은 목록에서 뺍니다. 상담사가 이제 열어 보고 싶은 장면을 이미 일어난 일처럼 기록하지 마세요.
kind는 과제·실행 범위(task_scope), 양가감정·준비도(ambivalence), 해석 보완·정정(interpretation), 목표 우선순위(goal_priority), 공개 경계(disclosure_boundary) 중 하나입니다.
issue에는 구체적인 사안을, counselor_offer에는 상담사가 제시한 내용을, client_position에는 내담자가 말한 입장을 적으세요. agreed_scope는 내담자가 실제로 수용한 범위, open_point는 다음 행동에 영향을 주는 미확인점입니다. 확인할 수 없는 내용은 빈 문자열로 두세요. 새 해석을 제시하거나 숨은 동기를 추측하지 마세요.

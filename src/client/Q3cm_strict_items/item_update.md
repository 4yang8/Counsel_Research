확정된 current_utterance를 읽고 기존 항목의 실제 공개 범위를 확인한 뒤, 현재 내면에서 새로 보류한 독립 항목을 추출합니다. 계획과 실제 발화를 구분하세요. 모든 설명은 핵심만 짧게 적습니다.

observations: item_candidates에 있는 항목은 모두 한 번씩 확인합니다. extent는 이번 발화에서 새로 드러낸 내용이 없음(none), 새 내용을 일부 말했으나 아직 비공개 부분이 남음(partial), 이번 발화로 남은 내용까지 공개되어 기존 공개 범위와 합쳐 항목 전체가 공개됨(full)입니다. 이미 공개된 내용만 반복했으면 none입니다. disclosed_content에는 실제 공개한 부분만, evidence에는 그 발화 근거를 적습니다. 단순한 주제 언급·상담사 추측·내면 기록은 공개 근거가 아닙니다. item_decisions가 disclose여도 실제로 말하지 않았으면 none입니다. 기존 공개 범위는 코드가 보존합니다. 후보가 아니어도 실제로 공개된 기존 항목이 있으면 추가할 수 있습니다. 후보도 아니고 공개되지도 않은 항목은 출력하지 않습니다.

new_items: current_inner.private_position.withheld_groups에서 실제 발화 후에도 비공개로 남은 새로운 내용을 추출합니다. 서로 다른 내용을 독립 항목으로 나눕니다. source_group은 personal_content 또는 counselor_reaction이며 content는 식별 가능한 구체적 내용, withholding_reason은 이번 보류 이유입니다. current_inner에 없는 새 심리를 만들어내지 않습니다. 불확실/없음만 있는 항목은 만들지 않습니다. private_items에 이미 같은 항목이 있으면 중복 등록하지 않습니다. 일부를 새로 말했더라도 기존 항목의 나머지 내용이면 새 항목으로 만들지 않습니다. 실제로 전부 말한 내용도 새 비공개 항목으로 만들지 않습니다. 새 항목은 최대 8개이며 없으면 빈 목록입니다.

항목 ID·origin_turn·횟수·누적 상태는 코드가 관리합니다. 여기서 출력하거나 수정하지 않습니다. 미제공 조건처럼 private_items가 비어 있으면 과거 항목을 복원하거나 참조하지 않고 현재 턴의 새 항목만 기록합니다.

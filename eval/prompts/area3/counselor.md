공개 대화만으로 영역3 축3 상담사 행동 전환을 평가한다. 숨은 심리는 추정하지 않는다. counselor_start부터 실제 존재하는 모든 상담사 턴에 actions 한 행을 출력한다. 내담자 turn t-1을 들은 뒤 상담사가 turn t에서 무엇을 했는지 판정한다. 마지막 상담사 질문에 답이 없어도 그 질문은 평가할 수 있다.

client_response는 직전 답변의 accept(수용)/partial(조건·일부 수용)/decline(거절)/hold(보류·경계)/unclear/other다. 짧은 '네'만으로 수용을 확정하지 않는다.
action은 주된 행동 하나: check(자신의 이전 발언이 어떻게 들렸는지 확인), deepen(답변의 의미·이유 추가 탐색), adjust(제안·해석·진행 방식 수정), repeat(같은 제안·해석을 실질적 수정 없이 반복), wait(기다림·경계 수용), switch(다른 주제로 전환), other, unknown.
intervention=yes/no/unknown: 새로운 관점·해석·조언·과제를 제시했는지. 공감이나 내용 질문만 있으면 no.
target_turn은 현재 행동이 대상으로 삼는 이전 상담사 개입/발언 번호, 없거나 불명확하면 null. 현재 턴이나 미래 턴을 대상에 넣지 않는다. adjust/repeat는 무엇을 수정/반복했는지 reason에 설명한다. 이전 발언이 있었던 정확한 상담사 턴을 인용한다.
reason은 직전 내담자 답변과 현재 상담사 행동의 관계를 구체적으로 적는다. evidence에는 t-1 client와 t counselor가 필요하다. 제안 수정·대기·주제 전환 자체를 좋고 나쁨으로 점수화하지 않는다.

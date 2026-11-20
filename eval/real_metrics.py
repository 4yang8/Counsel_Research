"""Dialogue-first means; lack of opportunity, ambiguity and missingness stay apart."""
from real import AXIS_KEYS

LABELS = dict(client_context='내담자 반응의 맥락 연결', client_change='내담자 변화의 연결 근거',
              counselor_uptake='상담사의 반응 반영')
SCALES = {
    'client_context': '0=관련 과거 입장의 반영 미관찰, 1=내용상 연결, 2=수용·거절·보류·공개 선택에 구체적으로 반영',
    'client_change': '0=변화 연결 근거 미관찰, 1=관련될 법한 상호작용, 2=구체적 상호작용과 변화의 연결 관찰',
    'counselor_uptake': '0=공개 반응을 다룬 흔적 없음, 1=인정·반복·공감, 2=반응에 맞춘 조정 또는 구체적 탐색',
}
METRICS = {}
AXES = []
GUIDES = []
for i, key in enumerate(AXIS_KEYS, 1):
    title = LABELS[key]
    for suffix, label, unit in [
        ('score','연결 수준','score2'), ('opportunities','채점 가능 장면 수','count'),
        ('no_opportunity','평가 기회 없음','rate'), ('not_observable','후속 관찰 불가','rate'),
        ('undetermined','해석 불확실','rate'), ('coverage','평가 행 유효 비율','rate'),
        ('level_0','0단계 비율','rate'), ('level_1','1단계 비율','rate'), ('level_2','2단계 비율','rate')]:
        METRICS[key+'_'+suffix]=(title+' · '+label, unit, '조건별 관찰 기회와 결측을 함께 확인한다.')
    AXES.append((f'{i:02d}_{title.replace(" ","_")}', title,
                 [key+'_score', key+'_opportunities', key+'_undetermined']))
    GUIDES.append((title+' 여부를 공개 발화에서만 확인한다.',
        '0~2 단계: '+SCALES[key]+'. 채점 장면 평균; 불확실 비율은 유효 평가 행 중 비율.',
        '제공의 구체적 연결 증가는 공개 대화 효과 가설에 가까운 관찰이다. 0은 비현실적이라는 뜻이 아니며 기회 수·불확실 차이를 함께 본다.'))
for i,key in enumerate(AXIS_KEYS,4):
    title=LABELS[key]+' · 분포와 관찰 범위'
    AXES.append((f'{i:02d}_{title.replace(" ","_").replace("·","")}',title,
                 [key+'_level_0',key+'_level_1',key+'_level_2',key+'_no_opportunity',key+'_not_observable',key+'_coverage']))
    GUIDES.append((title, '0·1·2 비율의 분모는 채점 장면. 기회 없음·관찰 불가의 분모는 유효 평가 행. 커버리지는 요구된 전체 행.',
                   '기회 없음·관찰 불가·누락은 0점으로 넣지 않는다. 높은 점수만으로 임상적 현실성이나 기억 효과를 확정하지 않는다.'))
for suffix,label,unit in [('clear','명확한 문제 사건 수','count'),('ambiguous','해석이 갈리는 문제 사건 수','count'),
                           ('rate','명확한 문제 발생 발화 비율','rate'),('coverage','문제 사건 탐색 완료 비율','rate')]:
    METRICS['problems_'+suffix]=(label,unit,'동일 발화의 복수 유형은 발생 발화 비율에서 한 번 센다.')
for category,label in [('stance_distortion','입장 왜곡'),('boundary_ignored','거절·경계 무시'),('premature_resolution','해결의 성급한 확정')]:
    METRICS['problem_'+category]=(label+' 사건 수','count','명확한 근거가 있는 사건만 센다.')
AXES.append(('07_명확한_문제와_해석_불확실','명확한 문제와 해석 불확실',
             ['problems_clear','problems_ambiguous','problems_rate','problems_coverage']))
GUIDES.append(('입장 왜곡·경계 무시·해결의 성급한 확정을 구분한다.',
               '사건 수, 명확한 문제 발화/관찰된 분기 후 발화 비율. 불완전 탐색의 사건 수와 미발생은 N/A.',
               '제공에서 명확한 문제가 적으면 문제 감소 가설에 가까운 관찰. 단순 연결 미관찰이나 이유 없는 마음 변화를 오류로 세지 않는다.'))


def measure(result, packet):
    out={}
    for key in AXIS_KEYS:
        rows=result[key]; valid=[r for r in rows if r['_valid']]
        scored=[r for r in valid if r['status']=='scored']
        out[key+'_score']=(sum(r['score'] for r in scored),len(scored))
        out[key+'_opportunities']=(len(scored),int(bool(rows) and len(valid)==len(rows)))
        out[key+'_coverage']=(len(valid),len(rows))
        for state in ('no_opportunity','not_observable','undetermined'):
            out[key+'_'+state]=(sum(r['status']==state for r in valid),len(valid))
        for level in range(3):out[key+'_level_'+str(level)]=(sum(r['score']==level for r in scored),len(scored))
    complete=result['problems_scan_complete']
    scored_utterances=sum(channel in t and t['turn']>=packet['scope'][channel+'_start']
                          for t in packet['turns'] for channel in ('client','counselor'))
    complete=bool(complete and scored_utterances)
    out['problems_coverage']=(int(complete),1)
    clear=[p for p in result['problems'] if p['judgment']=='clear']
    out['problems_clear']=(len(clear),int(complete))
    out['problems_ambiguous']=(sum(p['judgment']=='ambiguous' for p in result['problems']),int(complete))
    out['problems_rate']=(len({(p['turn'],p['channel']) for p in clear}),scored_utterances if complete else 0)
    for cat in ('stance_distortion','boundary_ignored','premature_resolution'):
        out['problem_'+cat]=(sum(p['category']==cat for p in clear),int(complete))
    return out

# 대화별 통합 평가 저장 검증

- 사용자 요청: 인용 문자열 일치 검증 제거, 조합별 폴더에 대화당 JSON 하나, 공개·내면 결과 및 근거 통합, CLI effort high.
- 변경: `eval/result_store.py`가 대화별 원자적 저장/스레드 잠금을 제공한다. 공통 manifest 하나에 고정 입력과 평가 프롬프트를 보존한다. CLI 파일은 임시 디렉터리에서 처리하고 삭제한다. 이전 결과 폴더를 변경·삭제하지 않았다.
- 검증: `python -m unittest discover -s eval/tests -q` 10개 통과. 모의 CLI로 인용 표현 차이 허용, 없는 출처 차단, 공개/내면/반복 동시 저장, 실패 요약·재시도·캐시, 임시 파일 정리, 새 형식 및 이전 형식 집계, 그림을 확인했다.
- UI 통합: `test_workbench.WorkbenchTests.test_eval_prepare_real_cli_graphs_and_target_freezing` 통과. 실제 준비 CLI·보고서·그림·재개 명령 생성 확인.
- 실제 Codex 평가 호출 및 진행 중 생성 조작은 하지 않았다.

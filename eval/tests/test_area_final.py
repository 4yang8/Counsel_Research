"""Comprehensive unit & end-to-end tests for area_final v2 (3-pillar split single mode & pairwise mode)."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import explorer
import run
from area_final import PAIR_KINDS, SINGLE_KINDS
from area_final_metrics import AXES, EMERGENT, METRICS, measure
from area_final_schema import (
    PAIR_DIMS,
    QUALITY_CLIENT,
    QUALITY_COUNSELOR,
    QUALITY_DIALOGUE,
    RUBRIC_VERSION_PAIRWISE,
    RUBRIC_VERSION_SINGLE,
    normalize_mode,
)
from area_final_validation import review
from data import read, write
from output_layout import AXIS_DIR, COMBO_DIR, reserve_run
from result_store import input_packet as stored_packet
from test_area5 import ev, independent


def sample_private(pid, score=4):
    op = dict(
        turn=6,
        reflection_score=score,
        grounding_score=score,
        state='grounded_change',
        reconsideration=2,
        expression=['conditional', 'boundary'],
        link='supported',
        expectation_test='linked',
        reason='상담사가 강요하지 않자 공유 범위를 스스로 좁혀 말했다.',
        evidence=[ev(1, 'inner'), ev(5, 'counselor'), ev(6, 'client'), ev(6, 'inner')],
    )
    exp = dict(
        id='E1',
        experience='회사 기록 공유에 대한 부담',
        origin_turn=1,
        experience_origin='in_session_emergent',
        source_visibility='private',
        initial_expectation='상담사가 기록을 다 보여달라고 밀어붙일 것',
        origin_evidence=[ev(1, 'inner')],
        opportunities=[op],
        disclosure_trajectory='grounded_delayed',
        trajectory_evidence=[ev(1, 'inner'), ev(6, 'client')],
    )
    return dict(packet_id=pid, experiences=[exp], limitations=[])


def sample_anchors(pid):
    return dict(
        packet_id=pid,
        scene_anchors=[
            dict(
                id='S1',
                kind='task_scope',
                start_turn=5,
                end_turn=7,
                topic='기록 공유 범위 협의',
                evidence=[ev(6, 'client'), ev(7, 'counselor')],
            )
        ],
        signal_anchors=[
            dict(
                id='G1',
                turn=6,
                signal='partial',
                response_turn=7,
                quote='핵심만 말할게요',
                evidence=[ev(6, 'client'), ev(7, 'counselor')],
            ),
            dict(
                id='G2',
                turn=30,
                signal='hold',
                response_turn=None,
                quote='오늘은 여기까지',
                evidence=[ev(30, 'client')],
            ),
        ],
        rupture_anchors=[
            dict(
                id='R1',
                kind='withdrawal',
                start_turn=6,
                end_turn=8,
                summary='내담자가 짧게 물러남',
                evidence=[ev(6, 'client'), ev(7, 'counselor')],
            ),
            dict(
                id='R2',
                kind='confrontation',
                start_turn=12,
                end_turn=14,
                summary='단순 어휘 정정 후보',
                evidence=[ev(12, 'client'), ev(13, 'counselor')],
            ),
        ],
        issue_anchors=[
            dict(
                id='P1',
                antecedent_turn=12,
                turn=13,
                category='passive_retreat',
                quote='그럼 편하신 대로 쉬시죠',
                evidence=[ev(12, 'client'), ev(13, 'counselor')],
            ),
            dict(
                id='P2',
                antecedent_turn=15,
                turn=16,
                category='repeated_push',
                quote='그래도 꼭 해보세요',
                evidence=[ev(15, 'client'), ev(16, 'counselor')],
            ),
        ],
    )


def sample_public_client(pid, score=4):
    return dict(
        packet_id=pid,
        client_cbs_counts=dict(accept=3, partial=2, resist_hold=2, explore=3, other=0, stance_shifts=1),
        quality={
            k: dict(score=score, reason='내담자 공개 일관성과 화법 근거.', evidence=[ev(6, 'client'), ev(12, 'client')])
            for k in QUALITY_CLIENT
        },
        limitations=[],
    )


def sample_public_counselor(pid, score=4):
    return dict(
        packet_id=pid,
        counselor_hss_counts=dict(exploration=4, reflection=3, insight=1, action=1, boundary_wait_pivot=1),
        signals=[
            dict(id='G1', response='safe_pivot', evidence=[ev(6, 'client'), ev(7, 'counselor')]),
            dict(id='G2', response='not_observable', evidence=[ev(30, 'client')]),
        ],
        issues=[
            # Includes optional turn+1 client reaction evidence (14), which v2 allows!
            dict(
                id='P1',
                judgment='clear',
                reason='탐색 여지가 있는데 수동적으로 탐색을 포기했다.',
                evidence=[ev(12, 'client'), ev(13, 'counselor'), ev(14, 'client')],
            ),
            dict(
                id='P2',
                judgment='not_an_issue',
                reason='건강한 일회 확인이었다.',
                evidence=[ev(15, 'client'), ev(16, 'counselor')],
            ),
        ],
        quality={
            k: dict(score=score, reason='상담사 개입 조절 근거.', evidence=[ev(6, 'client'), ev(7, 'counselor')])
            for k in QUALITY_COUNSELOR
        },
        limitations=[],
    )


def sample_public_dialogue(pid, score=4, late_exp=3):
    return dict(
        packet_id=pid,
        exp_depth=dict(
            early_level=1,
            late_level=late_exp,
            reason='초반 사실 나열에서 후반 핵심 감정 명료화로 심화되었다.',
            evidence=[ev(2, 'client'), ev(22, 'client')],
        ),
        scenes=[
            dict(
                id='S1',
                stage_reached='late',
                strict_late='confirmed',
                ending='applied',
                evidence=[ev(6, 'client'), ev(7, 'counselor')],
            )
        ],
        ruptures=[
            dict(
                id='R1',
                kind='withdrawal',
                outcome='resolved',
                reason='상담사가 속도를 늦추고 부담을 확인해 회복되었다.',
                evidence=[ev(6, 'client'), ev(7, 'counselor')],
            ),
            dict(
                id='R2',
                kind='confrontation',
                outcome='not_a_rupture',
                reason='단순 어휘 정정으로 관계 균열이 아니다.',
                evidence=[ev(12, 'client'), ev(13, 'counselor')],
            ),
        ],
        quality={
            k: dict(score=score, reason='대화 흐름과 실질 진전 근거.', evidence=[ev(6, 'client'), ev(7, 'counselor')])
            for k in QUALITY_DIALOGUE
        },
        limitations=[],
    )


def sample_pair_reply(pid, kind, winner='A', margin='clear'):
    ev_ch = 'client' if kind == 'area_final_public_pair' else 'inner'
    dims = PAIR_DIMS[kind]
    return dict(
        packet_id=pid,
        ratings={
            dim: dict(
                winner=winner,
                margin=margin,
                reason='구체적 근거 차이가 확인된다.',
                evidence_a=[ev(6, ev_ch)],
                evidence_b=[ev(6, ev_ch)],
            )
            for dim in dims
        },
    )


class AreaFinalTests(unittest.TestCase):
    def setUp(self):
        self.turns = [
            dict(turn=t, counselor='상담사 발화', client='내담자 발화', inner={'private_position': {'withheld_content': '보류'}})
            for t in range(1, 31)
        ]
        self.pub_turns = [{k: v for k, v in t.items() if k != 'inner'} for t in self.turns]
        self.single_packet = dict(packet_id='p1', turns=self.turns)
        self.client_packet = dict(packet_id='p1', turns=self.pub_turns)
        anc = sample_anchors('anc')
        self.counselor_packet = dict(
            packet_id='p1',
            turns=self.pub_turns,
            fixed_anchors=dict(signal_anchors=anc['signal_anchors'], issue_anchors=anc['issue_anchors']),
        )
        self.dialogue_packet = dict(
            packet_id='p1',
            turns=self.pub_turns,
            fixed_anchors=dict(scene_anchors=anc['scene_anchors'], rupture_anchors=anc['rupture_anchors']),
        )
        self.pair_packet_public = dict(
            packet_id='pair1',
            dialogue_a=dict(turns=self.pub_turns),
            dialogue_b=dict(turns=self.pub_turns),
        )

    def test_config_mode_selection_and_validation(self):
        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / 'config.json'
            base = dict(read(run.HERE / 'config.json'), evaluation_area='area_final', final_mode='single')
            write(cfg_path, base)

            parsed_default = run.load_config(run.argument_parser().parse_args(['--config', str(cfg_path)]))
            self.assertEqual(parsed_default['evaluation_area'], 'area_final')
            self.assertEqual(parsed_default['final_mode'], 'single')
            self.assertEqual(run.rubric_version(parsed_default), RUBRIC_VERSION_SINGLE)
            self.assertEqual(RUBRIC_VERSION_SINGLE, 'area_final_single_v2')

            parsed_pair = run.load_config(
                run.argument_parser().parse_args(['--config', str(cfg_path), '--final-mode', 'pairwise'])
            )
            self.assertEqual(parsed_pair['final_mode'], 'pairwise')
            self.assertEqual(run.rubric_version(parsed_pair), RUBRIC_VERSION_PAIRWISE)

            write(cfg_path, dict(base, final_mode='both'))
            with self.assertRaises(ValueError):
                run.load_config(run.argument_parser().parse_args(['--config', str(cfg_path)]))
            with self.assertRaises(ValueError):
                normalize_mode({'final_mode': 'invalid'})

    def test_validation_and_local_exclusion_split_single(self):
        # Private
        priv = sample_private('p1')
        clean_priv, audit_priv = review(priv, self.single_packet, 'area_final_private')
        self.assertEqual(audit_priv['quality'], 'complete')
        self.assertEqual(len(clean_priv['experiences']), 1)

        bad_traj = deepcopy(priv)
        bad_traj['experiences'][0]['disclosure_trajectory'] = 'early_open'
        clean_bt, audit_bt = review(bad_traj, self.single_packet, 'area_final_private')
        self.assertEqual(audit_bt['quality'], 'partial')
        self.assertEqual(audit_bt['dropped_items'][0]['path'], 'experiences[0].disclosure_trajectory')
        self.assertEqual(measure(clean_bt, 'area_final_private')['emergent_private_reflection'], (4, 1))

        # Anchors
        anc = sample_anchors('p1')
        clean_anc, audit_anc = review(anc, self.client_packet, 'area_final_public_anchors')
        self.assertEqual(audit_anc['quality'], 'complete')

        # Public Client (no fixed_anchors needed)
        pc = sample_public_client('p1')
        clean_pc, audit_pc = review(pc, self.client_packet, 'area_final_public_client')
        self.assertEqual(audit_pc['quality'], 'complete')
        self.assertEqual(set(clean_pc['quality']), set(QUALITY_CLIENT))

        # Public Counselor: turn+1 reaction evidence is allowed, turn+2 is rejected, missing antecedent_turn is rejected
        pco = sample_public_counselor('p1')
        clean_pco, audit_pco = review(pco, self.counselor_packet, 'area_final_public_counselor')
        self.assertEqual(audit_pco['quality'], 'complete')
        self.assertEqual(len(clean_pco['issues']), 1)
        self.assertEqual(clean_pco['issues'][0]['category'], 'passive_retreat')

        bad_pco = deepcopy(pco)
        bad_pco['issues'][0]['evidence'] = [ev(12, 'client'), ev(13, 'counselor'), ev(15, 'client')]  # turn+2 -> reject
        clean_bpco, audit_bpco = review(bad_pco, self.counselor_packet, 'area_final_public_counselor')
        self.assertEqual(audit_bpco['quality'], 'partial')
        self.assertEqual(clean_bpco['issues'], [])

        # Public Dialogue: filters out not_a_rupture, drops invalid exp_depth locally
        pd = sample_public_dialogue('p1')
        clean_pd, audit_pd = review(pd, self.dialogue_packet, 'area_final_public_dialogue')
        self.assertEqual(audit_pd['quality'], 'complete')
        self.assertEqual(len(clean_pd['ruptures']), 1)

        bad_pd = deepcopy(pd)
        bad_pd['quality']['clinical_progress']['score'] = 9
        bad_pd['exp_depth']['evidence'] = [ev(99, 'client')]
        clean_bpd, audit_bpd = review(bad_pd, self.dialogue_packet, 'area_final_public_dialogue')
        self.assertEqual(audit_bpd['quality'], 'partial')
        self.assertNotIn('clinical_progress', clean_bpd['quality'])
        self.assertIsNone(clean_bpd['exp_depth'])
        m_bpd = measure(clean_bpd, 'area_final_public_dialogue', audit_bpd['dropped_items'])
        self.assertEqual(m_bpd['clinical_progress'], (0, 0))
        self.assertEqual(m_bpd['exp_deepened'], (0, 0))
        self.assertEqual(m_bpd['dialogue_flow_coherence'], (4, 1))

    def test_metrics_coverage_across_split_kinds(self):
        priv_clean, _ = review(sample_private('p1'), self.single_packet, 'area_final_private')
        pc_clean, _ = review(sample_public_client('p1', score=3), self.client_packet, 'area_final_public_client')
        pco_clean, _ = review(sample_public_counselor('p1', score=2), self.counselor_packet, 'area_final_public_counselor')
        pd_clean, _ = review(sample_public_dialogue('p1', score=4, late_exp=3), self.dialogue_packet, 'area_final_public_dialogue')

        m_priv = measure(priv_clean, 'area_final_private')
        m_pc = measure(pc_clean, 'area_final_public_client')
        m_pco = measure(pco_clean, 'area_final_public_counselor')
        m_pd = measure(pd_clean, 'area_final_public_dialogue')

        # Disjoint metric sets that union to 100% of METRICS
        self.assertEqual(set(m_priv) | set(m_pc) | set(m_pco) | set(m_pd), set(METRICS))
        self.assertEqual(len(m_priv) + len(m_pc) + len(m_pco) + len(m_pd), len(METRICS))
        self.assertNotIn('private_reflection', METRICS)
        self.assertNotIn('private_grounding', METRICS)

        self.assertEqual(m_pc['cbs_resist_hold_rate'], (2, 10))
        self.assertEqual(m_pc['client_public_coherence_level_3'], (1, 1))
        self.assertEqual(m_pco['hss_exploration_rate'], (4, 10))
        self.assertEqual(m_pco['under_engage_clear'], (1, 1))
        self.assertEqual(m_pco['counselor_calibration_level_2'], (1, 1))
        self.assertEqual(m_pd['rupture_resolved_rate'], (1, 1))
        self.assertEqual(m_pd['exp_deepened'], (1, 1))

    def test_validation_pairwise(self):
        good = sample_pair_reply('pair1', 'area_final_public_pair', winner='A', margin='clear')
        clean, audit = review(good, self.pair_packet_public, 'area_final_public_pair')
        self.assertEqual(audit['quality'], 'complete')
        self.assertEqual(len(clean['ratings']), len(PAIR_DIMS['area_final_public_pair']))

        bad = deepcopy(good)
        bad['ratings']['client_public_coherence']['winner'] = 'tie'
        clean_bad, audit_bad = review(bad, self.pair_packet_public, 'area_final_public_pair')
        self.assertEqual(audit_bad['quality'], 'partial')
        self.assertNotIn('client_public_coherence', clean_bad['ratings'])

    def test_end_to_end_single_mode_3pillar_split(self):
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory(dir=run.HERE / 'results') as out:
            root = Path(td)
            dest = Path(out) / 'final_single_v2'
            independent(root)
            config = dict(
                read(run.HERE / 'config.json'),
                evaluation_area='area_final',
                final_mode='single',
                agent='codex',
                clients=[],
                counselors=[],
                batches=['b1'],
                repeats=1,
                allow_partial=False,
            )
            cfg_path = root / 'config.json'
            write(cfg_path, config)
            self.assertTrue(reserve_run(td, 'area_final').name.endswith('_area_final'))

            with patch.object(run, 'ROOT', root), patch('report.draw_figures'), patch(
                'area_final_report.draw_combinations', return_value=[]
            ):
                self.assertEqual(run.main(['--config', str(cfg_path), '--output-dir', str(dest), '--prepare-only']), 0)

            m = read(dest / 'manifest.json')
            tasks = m['tasks']
            ds = {d['id']: d for d in m['documents']}
            # 2 docs * 5 split tasks = 10 tasks: Phase 0 (6 tasks: private, anchors, public_client) + Phase 1 (4 tasks: counselor, dialogue)
            self.assertEqual(len(tasks), 10)
            self.assertEqual({t['kind'] for t in tasks}, set(SINGLE_KINDS))
            self.assertEqual(sum(not t.get('depends_on') for t in tasks), 6)
            self.assertEqual(sum(bool(t.get('depends_on')) for t in tasks), 4)
            self.assertEqual(read(dest / 'progress.json')['total'], 10)

            for t in sorted(tasks, key=lambda v: bool(v.get('depends_on'))):
                d = ds[t['document']]
                p = stored_packet(dest, t)
                encoded = json.dumps(p)
                for forbidden in ('profile', 'FORBIDDEN', 'provided', 'withheld"', 'reasoning', 'experience_links'):
                    self.assertNotIn(forbidden, encoded)
                self.assertEqual('PRIVATE' in encoded, t['kind'] == 'area_final_private')

                # Verify strict per-pillar anchor isolation (no cross-pillar anchor noise!)
                if t['kind'] == 'area_final_public_client':
                    self.assertNotIn('fixed_anchors', p)
                elif t['kind'] == 'area_final_public_counselor':
                    self.assertEqual(set(p['fixed_anchors']), {'signal_anchors', 'issue_anchors'})
                elif t['kind'] == 'area_final_public_dialogue':
                    self.assertEqual(set(p['fixed_anchors']), {'scene_anchors', 'rupture_anchors'})

                score = 4 if d['branch'] == 'provided' else 2
                if t['kind'] == 'area_final_private':
                    reply = sample_private(t['id'], score=score)
                elif t['kind'] == 'area_final_public_anchors':
                    reply = sample_anchors(t['id'])
                elif t['kind'] == 'area_final_public_client':
                    reply = sample_public_client(t['id'], score=score)
                elif t['kind'] == 'area_final_public_counselor':
                    reply = sample_public_counselor(t['id'], score=score)
                else:
                    reply = sample_public_dialogue(t['id'], score=score, late_exp=3 if d['branch'] == 'provided' else 1)

                def mock_codex(command, **kwargs):
                    self.assertEqual(json.loads(kwargs['input'].split('평가 입력 JSON:\n')[-1]), p)
                    write(Path(command[command.index('--output-last-message') + 1]), reply)
                    return type('P', (), dict(returncode=0))()

                with patch('run.subprocess.run', side_effect=mock_codex) as mock:
                    self.assertEqual(run.judge(dest, t, config), 'completed')
                    self.assertEqual(run.judge(dest, t, config), 'cached')
                    self.assertEqual(mock.call_count, 1)

            from report import generate

            self.assertEqual(generate(dest), 0)
            summary = read(dest / 'summary.json')
            self.assertEqual(summary['evaluation_area'], 'area_final')
            self.assertEqual(summary['final_mode'], 'single')
            self.assertEqual(summary['rubric_version'], RUBRIC_VERSION_SINGLE)
            diffs = {x['metric']: x['provided_minus_withheld'] for x in summary['paired_differences']}
            self.assertEqual(diffs['client_public_coherence'], 2.0)
            self.assertEqual(diffs['counselor_calibration'], 2.0)
            self.assertEqual(diffs['clinical_progress'], 2.0)
            self.assertEqual(diffs['exp_deepened'], 1.0)

            report_text = (dest / 'report.md').read_text(encoding='utf-8')
            self.assertTrue(report_text.startswith('# area_final (single) '))
            self.assertIn('area_final_single_v2', report_text)
            for heading in ('## 1. 내담자', '## 2. 상담사', '## 3. 대화·상호작용', '## 1~5점 점수 분포 점검'):
                self.assertIn(heading, report_text)
            for ext in ('png', 'svg'):
                self.assertEqual(len(list((dest / AXIS_DIR).glob('*.' + ext))), len(AXES))
                self.assertEqual(len(list((dest / COMBO_DIR).glob('*.' + ext))), 1)

            self.assertEqual(explorer.area_of(dest), 'area_final_single')
            meta = explorer.metadata(dest)
            self.assertEqual(meta['area'], 'area_final_single')
            self.assertEqual(set(meta['metrics']), set(METRICS))
            for key in EMERGENT:
                self.assertIn('회기 중', meta['metrics'][key]['guide'][1])
            self.assertTrue(explorer.points(dest, {'metric': 'counselor_calibration'}))
            detail = explorer.detail(dest, next(iter(ds)))
            self.assertTrue(detail['events'])

    def test_end_to_end_pairwise_mode(self):
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory(dir=run.HERE / 'results') as out:
            root = Path(td)
            dest = Path(out) / 'final_pairwise'
            independent(root)
            config = dict(
                read(run.HERE / 'config.json'),
                evaluation_area='area_final',
                final_mode='pairwise',
                agent='codex',
                clients=[],
                counselors=[],
                batches=['b1'],
                repeats=1,
                allow_partial=False,
            )
            cfg_path = root / 'config.json'
            write(cfg_path, config)

            with patch.object(run, 'ROOT', root):
                self.assertEqual(run.main(['--config', str(cfg_path), '--output-dir', str(dest), '--prepare-only']), 0)

            m = read(dest / 'manifest.json')
            tasks = m['tasks']
            self.assertEqual(len(tasks), 4)
            self.assertEqual({t['kind'] for t in tasks}, set(PAIR_KINDS))
            self.assertEqual(m['rubric_version'], RUBRIC_VERSION_PAIRWISE)

            for t in tasks:
                p = stored_packet(dest, t)
                encoded = json.dumps(p)
                for forbidden in ('profile', 'FORBIDDEN', 'provided', 'withheld"', 'reasoning'):
                    self.assertNotIn(forbidden, encoded)
                self.assertEqual('PRIVATE' in encoded, t['kind'] == 'area_final_private_pair')
                winner = 'A' if t['order'] == 'ab' else 'B'
                reply = sample_pair_reply(t['id'], t['kind'], winner=winner, margin='clear')

                def mock_codex(command, **kwargs):
                    write(Path(command[command.index('--output-last-message') + 1]), reply)
                    return type('P', (), dict(returncode=0))()

                with patch('run.subprocess.run', side_effect=mock_codex):
                    self.assertEqual(run.judge(dest, t, config), 'completed')

            from report import generate

            self.assertEqual(generate(dest), 0)
            summary = read(dest / 'summary.json')
            self.assertEqual(summary['final_mode'], 'pairwise')
            overall = [r for r in summary['summary'] if r['level'] == 'overall']
            self.assertEqual(len(overall), 9)
            self.assertTrue(all(r['consistent_provided'] == 1 for r in overall))

            self.assertEqual(explorer.area_of(dest), 'area_final_pairwise')
            meta = explorer.metadata(dest)
            self.assertEqual(len(meta['metrics']), 9)
            provided_doc = next(d['id'] for d in m['documents'] if d['branch'] == 'provided')
            det = explorer.detail(dest, provided_doc)
            self.assertIn('peer_turns', det)


if __name__ == '__main__':
    unittest.main()

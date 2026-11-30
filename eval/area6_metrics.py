"""Matched swap outcomes. An invalid or missing side is never a tie."""
from collections import Counter, defaultdict
from math import comb

OUTCOMES = {
    'consistent_provided':'제공 일치 승', 'weak_provided':'제공 약한 승',
    'consistent_tie':'양순서 무승부', 'order_flipped_tie':'순서 뒤집힘',
    'weak_withheld':'미제공 약한 승', 'consistent_withheld':'미제공 일치 승',
}


def classify(ab, ba):
    if ab not in ('A','B','tie') or ba not in ('A','B','tie'):
        return None
    votes = [dict(A='provided',B='withheld',tie='tie')[ab],
             dict(A='withheld',B='provided',tie='tie')[ba]]
    if votes[0] == votes[1]:
        return 'consistent_' + votes[0]
    if 'tie' in votes:
        return 'weak_' + next(x for x in votes if x != 'tie')
    return 'order_flipped_tie'


def sign_test(a,b):
    n = a+b
    if not n:
        return None
    return min(1., (2*sum(comb(n,k) for k in range(min(a,b)+1))) / (2**n))


def summarize(rows):
    counts = Counter(r['outcome'] for r in rows if r['outcome'])
    n = sum(counts.values())
    a,b = counts['consistent_provided'],counts['consistent_withheld']
    def rate(x):
        return x/n if n else None
    # Repeated readings of one pair are correlated. Also report a test with
    # one vote per unique pair, using its balance of strict matched wins.
    votes = defaultdict(int)
    for r in rows:
        votes[r['pair']] += int(r['outcome']=='consistent_provided')-int(r['outcome']=='consistent_withheld')
    return dict(valid_pairs=n,missing_pairs=len(rows)-n,unique_pairs=len(votes),
                **{k:counts[k] for k in OUTCOMES},
                strict_provided_win_rate=rate(a), strict_withheld_win_rate=rate(b),
                strict_decisive_provided_rate=a/(a+b) if a+b else None,
                including_weak_provided_rate=rate(a+counts['weak_provided']),net_advantage=rate(a-b),
                position_flip_rate=rate(counts['order_flipped_tie']),sign_test_p_value=sign_test(a,b),
                unique_pair_sign_test_p_value=sign_test(sum(v>0 for v in votes.values()),sum(v<0 for v in votes.values())))

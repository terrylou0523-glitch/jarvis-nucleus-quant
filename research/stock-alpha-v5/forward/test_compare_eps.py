import unittest
from datetime import datetime, timedelta, timezone
from compare_eps import compare, check, stamp

NOW = datetime(2026,12,14,16,0,tzinfo=timezone.utc)
CERT = {'XYZ':dict(split_free='yes',source='synthetic fixture',from_date='2026-09-01',
                   through_date='2026-12-14',verified_at_utc=NOW.isoformat())}


def sample(age=0, **changes):
    r=dict(ticker='XYZ',observed_at_utc=(NOW-timedelta(days=age)).isoformat(),
           status='OK',period='0q',period_end='2026-12-31',currency='USD',
           methodology='gaap',eps='2.00' if age else '2.20',analysts='5',rev30='999')
    return dict(r,**changes)


def pair(*prior,cert=CERT,now=None):
    return next(compare([now or sample()],[[r] for r in prior],cert))


class TestEPS(unittest.TestCase):
    def test_rolling_quarter(self):
        row=pair(sample(30,period='+1q'))
        self.assertEqual(row['audit'],'PAIRED')
        self.assertAlmostEqual(row['revision'],.10)

    def test_day_bounds(self):
        for days in [25,35]:
            self.assertEqual(pair(sample(days))['days'],days)
        for days in [24,36,0,-1]:
            self.assertEqual(pair(sample(days))['revision'],'')

    def test_ranking(self):
        self.assertEqual(pair(sample(26),sample(31),sample(30))['days'],30)
        self.assertEqual(pair(sample(29,eps='.005'),sample(31))['days'],31)

    def test_identity(self):
        for bad in [dict(period_end='2026-12-30'),dict(ticker='ZZZ'),dict(currency='EUR'),
                    dict(methodology='nongaap'),dict(analysts='4'),dict(eps='0'),
                    dict(eps='-1'),dict(eps='nan'),dict(status='UNMATCHED_EPS')]:
            self.assertEqual(pair(sample(30,**bad))['revision'],'')
            self.assertEqual(pair(sample(30),now=sample(**bad))['revision'],'')

    def test_actions(self):
        self.assertEqual(pair(sample(30),cert={})['revision'],'')
        for bad in [dict(source=''),dict(from_date='2026-10-16'),dict(split_free='no'),
                    dict(through_date='2026-12-13'),dict(verified_at_utc='2026-12-14T16:01:00Z')]:
            invalid={'XYZ':dict(CERT['XYZ'],**bad)}
            self.assertEqual(pair(sample(30),cert=invalid)['revision'],'')

    def test_duplicate_quarter(self):
        with self.assertRaises(ValueError):
            list(compare([sample()],[[sample(30),sample(30)]],CERT))

    def test_time(self):
        with self.assertRaises(ValueError):
            stamp('2026-12-14T04:30:00')
        self.assertEqual(check(sample(period_end='2031-12-30')),'PERIOD_OUT_OF_WINDOW')


if __name__ == '__main__':
    unittest.main()

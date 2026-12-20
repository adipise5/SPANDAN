"""Per-step decision record (v7.1): what a step decided, why, and the signals a calibrator will later use.

Every agent step in v7 ends with one of three decisions:

    auto    the output is released without an officer, because every hard rule passed and (once calibrated)
            p_ok >= threshold
    repair  a check failed and the step will try to fix its own output before asking (v7.2)
    ask     the officer must confirm or correct

plus `pending` while a step is waiting for its second phase (translation waits for the checker).

v7.1 added the record; v7.2 the translation repair loop (validation.REPAIR_ROUNDS). `p_ok` and `threshold` stay
None (uncalibrated) until a calibration is applied (v7.5, spandan/calibration.py); without one `auto` means "every
rule passed", exactly as before v7.
"""

DECISION_VERSION = 'decision-v1'

DECISIONS = ('auto', 'repair', 'ask', 'pending')

# Passage verdicts (validation.py) -> decision. 'retry' is a transient service error that the validator retries once.
_VERDICTS = {'pass': 'auto', 'clarify': 'ask', 'unresolved': 'ask', 'review': 'pending', 'retry': 'repair',
             'repair': 'repair'}


def decide(hard_failures, p_ok=None, threshold=None, can_repair=False):
    """The v7 decision rule. Any hard failure -> repair (if the step can repair) else ask, whatever p_ok says.
    With no failure: auto when uncalibrated (current behaviour) or when p_ok >= threshold; otherwise repair or ask."""
    if hard_failures:
        return 'repair' if can_repair else 'ask'
    if p_ok is None or threshold is None or p_ok >= threshold:
        return 'auto'
    return 'repair' if can_repair else 'ask'


def _translation_signals(record):
    attempts = record.get('attempts') or []
    last = attempts[-1] if attempts else {}
    checks = last.get('checks') or []
    signals = {'checks': len(checks), 'checks_failed': sum(1 for c in checks if not c.get('ok')),
               'layers': sorted({c.get('layer') for c in checks if c.get('layer')}),
               'attempts': len(attempts), 'machine_ms': record.get('machine_ms')}
    if (last.get('mt') or {}).get('contradiction') is not None:  # v7.7: dedicated MT agreement with model A
        signals['mt_contradiction'] = last['mt']['contradiction']
    for check in checks:
        if check.get('name') == 'Source-English NLI' and check.get('scores'):
            signals['xnli_contradiction'] = round(max(s.get('contradiction', 0.0) for s in check['scores']), 4)
        if check.get('name') == 'Cross-translation consistency' and check.get('scores'):
            # Worst contradiction across directions/sentences, as validation.cross_translation_nli uses it.
            signals['nli_contradiction'] = round(max(s.get('contradiction', 0.0) for s in check['scores']), 4)
    return signals, [c.get('name') for c in checks if not c.get('ok')]


def translation(record, table=None):
    """Decision record for one passage result from validation.Validator. Returns a dict; changes nothing itself.
    v7.5: with an applied calibration for 'translation' (spandan/thresholds.json), p_ok and the certified threshold
    are filled in, and a passing result below the threshold gets decision 'ask' (validation then holds it)."""
    from . import calibration
    signals, failed = _translation_signals(record)
    verdict = record.get('verdict')
    rounds = (record.get('repair') or {}).get('rounds', 0)
    decision = _VERDICTS.get(verdict, 'ask')
    if verdict == 'pass' and failed:  # cannot happen today; fail closed if it ever does
        decision = 'ask'
    p_ok, threshold = calibration.p_ok('translation', signals, rounds, table)
    if verdict == 'pass' and decision == 'auto':
        decision = decide(failed, p_ok, threshold)
    return {'version': DECISION_VERSION, 'step': 'translation', 'decision': decision, 'verdict': verdict,
            'slot': record.get('slot'), 'hard_failures': failed, 'p_ok': p_ok, 'threshold': threshold,
            'calibration': calibration.CALIBRATION_VERSION if p_ok is not None else 'none', 'repair_rounds': rounds,
            'signals': signals}

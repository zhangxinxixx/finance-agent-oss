import assert from 'node:assert/strict';
import { cases, liveRaw, liveModel, loader } from './strategy-test-harness.mjs';

const trust = loader()('@/components/strategy/liveStrategyTrust');
const BEFORE_EXPIRY = Date.parse('2026-10-21T00:09:00Z');
const AFTER_EXPIRY = Date.parse('2026-10-21T00:11:00Z');

function temporalRaw() {
  const raw = liveRaw();
  raw.updated_at = '2026-10-21T00:00:30Z';
  raw.live_market.timestamps.canonical = '2026-10-21T00:00:00Z';
  raw.live_market.timestamps.canonical_closed_at = '2026-10-21T00:00:00Z';
  raw.data_quality.canonical_candle = {
    ready: true,
    status: 'available',
    freshness_seconds: 30,
    closed_at: '2026-10-21T00:00:00Z',
  };
  return raw;
}

async function fresh(raw, now = BEFORE_EXPIRY) {
  return trust.isLiveStrategyFresh(await liveModel(raw), now);
}

await cases([
  ['T-bare-gate', async () => {
    const raw = temporalRaw();
    raw.data_quality.canonical_candle = { ready: true, status: 'available' };
    raw.live_market.timestamps.canonical_closed_at = null;
    assert.equal(await fresh(raw), false, 'a non-empty canonical gate without time evidence must fail closed');
  }],
  ['T-only-read-time', async () => {
    const raw = temporalRaw();
    raw.data_quality.canonical_candle = { ready: true, status: 'available', freshness_seconds: 30 };
    raw.live_market.timestamps.canonical_closed_at = null;
    raw.updated_at = '2026-10-21T00:00:30Z';
    assert.equal(await fresh(raw), false, 'updated_at must not be used as the market freshness anchor');
  }],
  ['T-invalid-time', async () => {
    const raw = temporalRaw();
    raw.data_quality.canonical_candle.closed_at = '2026-10-21T00:00:00';
    raw.live_market.timestamps.canonical_closed_at = '2026-10-21T00:00:00';
    assert.equal(await fresh(raw), false, 'offset-less timestamps must fail closed');
  }],
  ['T-real-closed-at', async () => {
    const nested = temporalRaw();
    nested.live_market.timestamps.canonical_closed_at = null;
    assert.equal(await fresh(nested), true, 'backend canonical closed_at must remain a valid freshness contract');
    assert.equal(await fresh(nested, AFTER_EXPIRY), false, 'a closed candle must expire at the backend max age');

    const inputCutoff = temporalRaw();
    inputCutoff.live_market.timestamps.canonical_closed_at = null;
    inputCutoff.data_quality.canonical_candle = {
      ready: true,
      status: 'available',
      input_cutoff: '2026-10-21T00:00:00Z',
    };
    assert.equal(await fresh(inputCutoff), true, 'input_cutoff remains a supported backend freshness contract');

    const timestampOnly = temporalRaw();
    timestampOnly.data_quality.canonical_candle = { ready: true, status: 'available', freshness_seconds: 30 };
    assert.equal(await fresh(timestampOnly), false, 'a bare live_market timestamp must not create a gate');
  }],
  ['T-explicit-expires', async () => {
    const raw = temporalRaw();
    delete raw.data_quality.canonical_candle;
    raw.live_market.timestamps.canonical_closed_at = null;
    raw.data_quality.valid_until = '2026-10-21T00:10:00Z';
    assert.equal(await fresh(raw), true, 'an explicit top-level valid_until is sufficient');
    assert.equal(await fresh(raw, AFTER_EXPIRY), false, 'an explicit valid_until must be enforced');
    raw.data_quality.canonical_candle = { ready: false, status: 'stale' };
    assert.equal(await fresh(raw), false, 'a top-level expiry must not override an explicit blocked canonical gate');
  }],
  ['T-server-time-plus-age', async () => {
    const raw = temporalRaw();
    delete raw.data_quality.canonical_candle;
    raw.live_market.timestamps.canonical_closed_at = null;
    raw.data_quality.server_time = '2026-10-21T00:00:00Z';
    raw.data_quality.freshness_seconds = 30;
    assert.equal(await fresh(raw), true, 'explicit server_time plus finite freshness is sufficient');
    assert.equal(await fresh(raw, Date.parse('2026-10-21T00:09:31Z')), false, 'server time plus age must expire');
  }],
]);

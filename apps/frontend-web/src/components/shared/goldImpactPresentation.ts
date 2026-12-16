import type { FAStatusTone } from './FAStatusPill';
import type { GoldImpact, GoldFactStatus } from '@/types/gold-workspace';

export interface GoldImpactPresentation { label: string; tone: FAStatusTone }
const unknown: GoldImpactPresentation = { label: '影响未知', tone: 'dim' };
const historical: GoldImpactPresentation = { label: '历史参考', tone: 'dim' };
export const impactPresentation: Record<GoldImpact, GoldImpactPresentation> = {
  supportive: { label: '利多', tone: 'up' }, pressure: { label: '利空', tone: 'down' },
  mixed: { label: '分歧', tone: 'warn' }, neutral: { label: '变化有限', tone: 'neutral' }, unconfirmed: unknown,
};
/** Legacy GoldFact presentation only. Does not assert projection publication/eligibility. */
export function legacyGoldImpact(value: unknown, reviewOnly = false, status?: GoldFactStatus): GoldImpactPresentation {
  if (reviewOnly || status === 'stale') return historical;
  if (status !== undefined && status !== 'fresh' && status !== 'recent') return unknown;
  return typeof value === 'string' && Object.prototype.hasOwnProperty.call(impactPresentation, value)
    ? impactPresentation[value as GoldImpact] : unknown;
}
/** Only for a validated saved projection's effective label. Never use stored direction here. */
export function effectiveGoldImpact(value: unknown, displayEligible: boolean, history = false): GoldImpactPresentation {
  if (history) return historical;
  if (!displayEligible) return unknown;
  return value === 'bullish' ? impactPresentation.supportive : value === 'bearish' ? impactPresentation.pressure
    : value === 'mixed' ? impactPresentation.mixed : unknown;
}

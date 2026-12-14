import { describe, expect, it } from 'vitest';
import type { EvaluatedListing, ReachabilityStatus } from '../naverLand/listingEvaluator';
import type { Trap } from '../domain/trap';
import { buildViewportSnapshot } from './viewportSnapshot';

function makeEvaluated(overrides: {
  articleId: string;
  title?: string | null;
  complexName?: string | null;
  housingType?: 'apartment' | 'villa' | 'officetel' | 'house';
  deal?: 'sale' | 'jeonse' | 'wolse';
  amountManwon?: number;
  monthlyRentManwon?: number;
  floorSpace?: number | null;
  floorInfo?: string | null;
  maintenanceFeeManwon?: number | null;
  rawDescription?: string;
  traps?: readonly Trap[];
  reachability?: ReachabilityStatus;
}): EvaluatedListing {
  const traps = overrides.traps ?? [];
  const listing = {
    housingType: overrides.housingType ?? 'officetel',
    deal: overrides.deal ?? 'wolse',
    amountManwon: overrides.amountManwon ?? 1000,
    monthlyRentManwon: overrides.monthlyRentManwon ?? 60,
    floorSpace: overrides.floorSpace !== undefined ? overrides.floorSpace : 26,
    locationId: 1,
  } as const;

  return {
    record: {
      articleId: overrides.articleId,
      complexId: 'c-1',
      complexName: overrides.complexName ?? '강남오피스텔',
      title: overrides.title ?? null,
      coordinates: { lat: 37.5, lng: 127.0 },
      listing,
      floorKind: traps.includes('substandardFloor') ? 'basement' : 'standard',
      floorInfo: overrides.floorInfo ?? '5/10',
      maintenanceFeeManwon:
        overrides.maintenanceFeeManwon !== undefined ? overrides.maintenanceFeeManwon : 10,
      hasShortTermKeyword: traps.includes('shortTerm'),
      hasPartialUnitKeyword: traps.includes('partialUnit'),
      rawDescription: overrides.rawDescription ?? '',
      source: 'fetch',
    },
    listing,
    traps,
    reachability: overrides.reachability ?? 'reachable',
    isFlagged: traps.length > 0,
  };
}

describe('buildViewportSnapshot', () => {
  it('returns zeroed counts and null stats when no listings are evaluated', () => {
    const snapshot = buildViewportSnapshot([], { requiredIntersectionEmpty: true });

    expect(snapshot).toEqual({
      totalListings: 0,
      flaggedCount: 0,
      reachability: { reachable: 0, outOfZone: 0, unknown: 0 },
      requiredIntersectionEmpty: true,
      trapCounts: {
        shortTerm: 0,
        partialUnit: 0,
        substandardFloor: 0,
        highMaintenanceFee: 0,
      },
      cleanStats: {
        amountManwon: null,
        monthlyRentManwon: null,
        maintenanceFeeManwon: null,
      },
      sampleListings: [],
    });
  });

  it('aggregates reachability, trap counts, and clean-only numeric stats', () => {
    const evaluations: EvaluatedListing[] = [
      makeEvaluated({
        articleId: '1',
        amountManwon: 1000,
        monthlyRentManwon: 50,
        maintenanceFeeManwon: 8,
        reachability: 'reachable',
      }),
      makeEvaluated({
        articleId: '2',
        amountManwon: 2000,
        monthlyRentManwon: 70,
        maintenanceFeeManwon: 12,
        reachability: 'reachable',
      }),
      makeEvaluated({
        articleId: '3',
        amountManwon: 3000,
        monthlyRentManwon: 90,
        maintenanceFeeManwon: 10,
        reachability: 'outOfZone',
      }),
      makeEvaluated({
        articleId: '4',
        amountManwon: 100,
        monthlyRentManwon: 30,
        maintenanceFeeManwon: 35,
        traps: ['substandardFloor', 'highMaintenanceFee'],
        reachability: 'unknown',
      }),
    ];

    const snapshot = buildViewportSnapshot(evaluations);

    expect(snapshot.totalListings).toBe(4);
    expect(snapshot.flaggedCount).toBe(1);
    expect(snapshot.reachability).toEqual({ reachable: 2, outOfZone: 1, unknown: 1 });
    expect(snapshot.trapCounts).toEqual({
      shortTerm: 0,
      partialUnit: 0,
      substandardFloor: 1,
      highMaintenanceFee: 1,
    });
    // Clean stats must exclude the flagged listing (100/30/35)
    expect(snapshot.cleanStats).toEqual({
      amountManwon: { min: 1000, median: 2000, max: 3000 },
      monthlyRentManwon: { min: 50, median: 70, max: 90 },
      maintenanceFeeManwon: { min: 8, median: 10, max: 12 },
    });
  });

  it('surfaces unusually cheap unflagged listings with descriptions first so subtle 미끼매물 can be spotted', () => {
    const longDesc =
      '전입신고 불가, 근린생활시설 용도, 즉시입주 가능, 보증보험 불가 조건입니다. ' +
      '추가 설명 '.repeat(20);
    const evaluations: EvaluatedListing[] = [
      makeEvaluated({
        articleId: 'normal-expensive',
        complexName: '정상A',
        amountManwon: 2000,
        monthlyRentManwon: 85,
        rawDescription: '남향 채광 좋음',
      }),
      makeEvaluated({
        articleId: 'suspicious-cheap',
        complexName: '수상한저가',
        amountManwon: 500,
        monthlyRentManwon: 35,
        rawDescription: longDesc,
      }),
      makeEvaluated({
        articleId: 'flagged-1',
        complexName: '함정매물',
        amountManwon: 100,
        monthlyRentManwon: 25,
        traps: ['shortTerm'],
        rawDescription: '단기임대 가능',
      }),
    ];

    const snapshot = buildViewportSnapshot(evaluations, { maxSamples: 2 });

    expect(snapshot.sampleListings).toHaveLength(2);
    expect(snapshot.sampleListings[0]?.name).toBe('수상한저가');
    expect(snapshot.sampleListings[0]?.description).toContain('전입신고 불가');
    expect(snapshot.sampleListings[0]?.description.length).toBeLessThanOrEqual(140);
    expect(snapshot.sampleListings[1]?.name).toBe('정상A');
  });

  it('prevents bare map-pin records without descriptions from crowding out rich-description listings', () => {
    const evaluations: EvaluatedListing[] = [
      // 5 bare lowball map-pin records with empty descriptions
      ...Array.from({ length: 5 }, (_, i) =>
        makeEvaluated({
          articleId: `pin-${i}`,
          complexName: null,
          title: null,
          amountManwon: 300,
          monthlyRentManwon: 25 + i,
          rawDescription: '',
        }),
      ),
      // Rich listing with subtle bait signal in description
      makeEvaluated({
        articleId: 'rich-bait',
        complexName: '미주(하바드텔)',
        amountManwon: 500,
        monthlyRentManwon: 50,
        rawDescription: '서울대입구 대로변.사업자가능.주차가능',
      }),
      makeEvaluated({
        articleId: 'rich-normal',
        complexName: '해동타운',
        amountManwon: 1000,
        monthlyRentManwon: 65,
        rawDescription: '가성비 좋은 원룸',
      }),
    ];

    const snapshot = buildViewportSnapshot(evaluations, { maxSamples: 5 });

    expect(snapshot.sampleListings).toHaveLength(5);
    const names = snapshot.sampleListings.map((s) => s.name);
    expect(names).toContain('미주(하바드텔)');
    expect(names).toContain('해동타운');
    // Still retains bare lowball outliers for missing-metadata detection
    expect(snapshot.sampleListings.some((s) => s.description === '')).toBe(true);
  });
});

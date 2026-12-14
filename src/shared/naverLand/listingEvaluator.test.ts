import { describe, expect, it } from 'vitest';
import { createCommuteConstraint } from '../domain/commute';
import {
  emptyCommuteOverlayState,
  type CommuteOverlayState,
  type IsochroneGeometry,
} from '../geo/isochrone';
import {
  evaluateListings,
  evaluateReachability,
  floorAreaBand,
} from './listingEvaluator';
import type { InterceptedListingRecord } from './listingPayload';

const GANGNAM_ZONE: IsochroneGeometry = {
  type: 'Polygon',
  coordinates: [
    [
      [127.0, 37.48],
      [127.08, 37.48],
      [127.08, 37.54],
      [127.0, 37.54],
      [127.0, 37.48],
    ],
  ],
};

function makeRecord(
  overrides: Partial<Omit<InterceptedListingRecord, 'listing'>> & {
    articleId: string;
    listing?: Partial<InterceptedListingRecord['listing']>;
  },
): InterceptedListingRecord {
  const { listing: listingOverrides, ...rest } = overrides;
  return {
    complexId: '102378',
    complexName: '헬리오시티',
    title: '헬리오시티',
    coordinates: { lat: 37.5, lng: 127.04 },
    floorKind: 'standard',
    floorInfo: '10/25',
    maintenanceFeeManwon: 12,
    hasShortTermKeyword: false,
    hasPartialUnitKeyword: false,
    rawDescription: '',
    source: 'fetch',
    ...rest,
    listing: {
      housingType: 'apartment',
      deal: 'wolse',
      amountManwon: 10000,
      monthlyRentManwon: 350,
      floorSpace: 84,
      locationId: 102378,
      leaseMonths: null,
      peerMedianEffective240: null,
      ...listingOverrides,
    },
  };
}

describe('floorAreaBand', () => {
  it('buckets exclusive floor space into 10 sqm bands and returns null when unknown', () => {
    expect(floorAreaBand(84)).toBe(80);
    expect(floorAreaBand(89)).toBe(80);
    expect(floorAreaBand(59)).toBe(50);
    expect(floorAreaBand(null)).toBeNull();
  });
});

describe('evaluateListings peerMedianEffective240 and detectTraps', () => {
  it('computes peerMedianEffective240 when >= 3 same-complex peers exist in the same housingType, deal, and area band', () => {
    // Peer costs (effectiveMonthlyCost240 = deposit + 240 * rent):
    // a1: 20000 + 240*400 = 116000
    // a2: 20000 + 240*420 = 120800
    // a3: 1000 + 240*150 = 37000  (2 * 37000 = 74000 < 116000 -> partialUnit!)
    // Sorted: [37000, 116000, 120800] -> median = 116000
    const records: InterceptedListingRecord[] = [
      makeRecord({
        articleId: 'a1',
        listing: { amountManwon: 20000, monthlyRentManwon: 400, floorSpace: 84 },
      }),
      makeRecord({
        articleId: 'a2',
        listing: { amountManwon: 20000, monthlyRentManwon: 420, floorSpace: 85 },
      }),
      makeRecord({
        articleId: 'a3',
        listing: { amountManwon: 1000, monthlyRentManwon: 150, floorSpace: 82 },
      }),
    ];

    const evaluated = evaluateListings(records, emptyCommuteOverlayState());

    expect(evaluated.get('a3')!.listing.peerMedianEffective240).toBe(116000);
    expect(evaluated.get('a3')!.traps).toEqual(['partialUnit']);
    expect(evaluated.get('a3')!.isFlagged).toBe(true);
    expect(evaluated.get('a1')!.traps).toEqual([]);
    expect(evaluated.get('a2')!.traps).toEqual([]);
  });

  it('falls back to peerMedianEffective240 = null (keyword-only) when fewer than 3 matching peers exist', () => {
    const records: InterceptedListingRecord[] = [
      makeRecord({
        articleId: 'b1',
        listing: { amountManwon: 20000, monthlyRentManwon: 400, floorSpace: 84 },
      }),
      makeRecord({
        articleId: 'b2',
        listing: { amountManwon: 1000, monthlyRentManwon: 150, floorSpace: 84 },
      }),
      // Different area band (59 sqm -> band 50), so does not count as peer
      makeRecord({
        articleId: 'b3',
        listing: { amountManwon: 20000, monthlyRentManwon: 400, floorSpace: 59 },
      }),
      // Different complex, so does not count as peer
      makeRecord({
        articleId: 'b4',
        complexId: '999999',
        listing: { amountManwon: 20000, monthlyRentManwon: 400, floorSpace: 84, locationId: 999999 },
      }),
      // Different deal (jeonse), so does not count as peer
      makeRecord({
        articleId: 'b5',
        listing: { deal: 'jeonse', amountManwon: 120000, monthlyRentManwon: 0, floorSpace: 84 },
      }),
    ];

    const evaluated = evaluateListings(records, emptyCommuteOverlayState());

    expect(evaluated.get('b2')!.listing.peerMedianEffective240).toBeNull();
    expect(evaluated.get('b2')!.traps).toEqual([]);
  });

  it('still flags partialUnit via keyword fallback when fewer than 3 peers exist', () => {
    const records: InterceptedListingRecord[] = [
      makeRecord({
        articleId: 'k1',
        hasPartialUnitKeyword: true,
        floorKind: 'basement',
        maintenanceFeeManwon: 16,
        listing: {
          housingType: 'villa',
          deal: 'wolse',
          amountManwon: 200,
          monthlyRentManwon: 50,
          floorSpace: 30,
        },
      }),
    ];

    const evaluated = evaluateListings(records, emptyCommuteOverlayState());
    expect(evaluated.get('k1')!.listing.peerMedianEffective240).toBeNull();
    expect(evaluated.get('k1')!.traps).toEqual([
      'partialUnit',
      'substandardFloor',
      'highMaintenanceFee',
    ]);
  });

  it('never computes peerMedianEffective240 or rental traps for outright sale listings', () => {
    const records: InterceptedListingRecord[] = [
      makeRecord({
        articleId: 's1',
        hasShortTermKeyword: true,
        hasPartialUnitKeyword: true,
        maintenanceFeeManwon: 45,
        listing: { deal: 'sale', amountManwon: 120000, monthlyRentManwon: 0, floorSpace: 84 },
      }),
      makeRecord({
        articleId: 's2',
        listing: { deal: 'sale', amountManwon: 130000, monthlyRentManwon: 0, floorSpace: 84 },
      }),
      makeRecord({
        articleId: 's3',
        listing: { deal: 'sale', amountManwon: 40000, monthlyRentManwon: 0, floorSpace: 84 },
      }),
    ];

    const evaluated = evaluateListings(records, emptyCommuteOverlayState());
    expect(evaluated.get('s1')!.listing.peerMedianEffective240).toBeNull();
    expect(evaluated.get('s1')!.traps).toEqual([]);
    expect(evaluated.get('s3')!.traps).toEqual([]);
  });
});

describe('evaluateReachability (Turf.js point-in-polygon)', () => {
  it('tags points inside requiredZone as reachable and outside as outOfZone', () => {
    const overlay: CommuteOverlayState = {
      requiredZone: GANGNAM_ZONE,
      requiredIntersectionEmpty: false,
      preferredOverlays: [],
      fitBounds: { south: 37.48, west: 127.0, north: 37.54, east: 127.08 },
    };

    expect(evaluateReachability({ lat: 37.51, lng: 127.04 }, overlay)).toBe('reachable');
    expect(evaluateReachability({ lat: 37.6, lng: 127.2 }, overlay)).toBe('outOfZone');
    expect(evaluateReachability(null, overlay)).toBe('unknown');
  });

  it('marks listings outOfZone when requiredIntersectionEmpty is true', () => {
    const overlay: CommuteOverlayState = {
      requiredZone: null,
      requiredIntersectionEmpty: true,
      preferredOverlays: [],
      fitBounds: null,
    };

    expect(evaluateReachability({ lat: 37.51, lng: 127.04 }, overlay)).toBe('outOfZone');
    expect(evaluateReachability(null, overlay)).toBe('outOfZone');
  });

  it('never marks listings outOfZone when only preferred overlays are active', () => {
    const overlay: CommuteOverlayState = {
      requiredZone: null,
      requiredIntersectionEmpty: false,
      preferredOverlays: [
        {
          constraint: createCommuteConstraint({
            label: '판교역',
            maxTravelMinutes: 20,
            priority: 'preferred',
          }),
          center: { lat: 37.3947, lng: 127.1112 },
          geometry: GANGNAM_ZONE,
        },
      ],
      fitBounds: { south: 37.48, west: 127.0, north: 37.54, east: 127.08 },
    };

    expect(evaluateReachability({ lat: 37.6, lng: 127.2 }, overlay)).toBe('reachable');
  });
});

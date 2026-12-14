import { describe, expect, it } from 'vitest';
import {
  classifyFloorKind,
  classifyStructuredFloorKind,
  detectTrapClassificationNeeds,
} from './listingSignals';

describe('classifyStructuredFloorKind', () => {
  it('returns standard for explicit above-ground numeric and mid/high floor labels', () => {
    expect(classifyStructuredFloorKind('12/15')).toBe('standard');
    expect(classifyStructuredFloorKind('5/10')).toBe('standard');
    expect(classifyStructuredFloorKind('1/3')).toBe('standard');
    expect(classifyStructuredFloorKind('7층')).toBe('standard');
    expect(classifyStructuredFloorKind('고/20')).toBe('standard');
    expect(classifyStructuredFloorKind('중/15')).toBe('standard');
  });

  it('returns basement or rooftop for explicit substandard floor labels', () => {
    expect(classifyStructuredFloorKind('B1/3')).toBe('basement');
    expect(classifyStructuredFloorKind('B2/5')).toBe('basement');
    expect(classifyStructuredFloorKind('반지하/4')).toBe('basement');
    expect(classifyStructuredFloorKind('지하1/4')).toBe('basement');
    expect(classifyStructuredFloorKind('지하 1층/3층')).toBe('basement');
    expect(classifyStructuredFloorKind('지층/3')).toBe('basement');
    expect(classifyStructuredFloorKind('옥탑/4')).toBe('rooftop');
    expect(classifyStructuredFloorKind('옥탑방/3')).toBe('rooftop');
  });

  it('returns null when floorInfo is missing or ambiguous (e.g. 저/5)', () => {
    expect(classifyStructuredFloorKind(null)).toBeNull();
    expect(classifyStructuredFloorKind('')).toBeNull();
    expect(classifyStructuredFloorKind('저/5')).toBeNull();
    expect(classifyStructuredFloorKind('저층')).toBeNull();
  });
});

describe('classifyFloorKind', () => {
  it('trusts explicit above-ground floorInfo even when description mentions subway, underground parking, or rooftop terrace', () => {
    expect(
      classifyFloorKind(
        '12/15',
        '지하철 2호선 역삼역 도보 3분, 지하주차장 B1~B4 완비, 루프탑 라운지 공용공간',
      ),
    ).toBe('standard');
  });

  it('does not false-positive on subway, underground parking, retail, or rooftop lounge when floorInfo is missing', () => {
    expect(classifyFloorKind(null, '지하철 2호선 역삼역 도보 5분 오피스텔')).toBe('standard');
    expect(classifyFloorKind(null, '지하주차장 완비 주차 B1~B4 가능')).toBe('standard');
    expect(classifyFloorKind(null, '지하 1층 편의점, 지하상가 연결')).toBe('standard');
    expect(classifyFloorKind(null, '공용 루프탑 테라스 및 피트니스')).toBe('standard');
  });

  it('still detects genuine basement and rooftop unit descriptions when floorInfo is missing', () => {
    expect(classifyFloorKind(null, '단독/다가구 반지하 월세 500/40')).toBe('basement');
    expect(classifyFloorKind(null, '해당층/총층 B1/3층')).toBe('basement');
    expect(classifyFloorKind(null, '전용12평(B1/3층)')).toBe('basement');
    expect(classifyFloorKind(null, '채광 좋은 옥탑방 월세')).toBe('rooftop');
    expect(classifyFloorKind(null, '4층 건물 옥탑 원룸')).toBe('rooftop');
  });
});

describe('detectTrapClassificationNeeds', () => {
  it('skips classification when floorInfo is explicit and description has no trap-adjacent keywords', () => {
    expect(
      detectTrapClassificationNeeds({
        deal: 'wolse',
        floorInfo: '12/15',
        isShortTermDealCode: false,
        leaseMonths: null,
        rawDescription: '역삼역 도보 5분 풀옵션 채광좋음',
      }),
    ).toEqual({
      floorKind: false,
      shortTerm: false,
      partialUnit: false,
    });
  });

  it('skips floorKind classification when floorInfo is explicit above-ground even if description mentions 지하철/루프탑', () => {
    expect(
      detectTrapClassificationNeeds({
        deal: 'wolse',
        floorInfo: '10/18',
        isShortTermDealCode: false,
        leaseMonths: null,
        rawDescription: '지하철 2호선 역삼역 도보 3분 지하주차장 루프탑 라운지',
      }),
    ).toEqual({
      floorKind: false,
      shortTerm: false,
      partialUnit: false,
    });
  });

  it('requests floorKind classification when floorInfo is missing/ambiguous and text has floor-adjacent keywords', () => {
    expect(
      detectTrapClassificationNeeds({
        deal: 'wolse',
        floorInfo: '저/15',
        isShortTermDealCode: false,
        leaseMonths: null,
        rawDescription: '지하철 2호선 역삼역 도보 3분 지하주차장',
      }),
    ).toEqual({
      floorKind: true,
      shortTerm: false,
      partialUnit: false,
    });
  });

  it('requests shortTerm and partialUnit classification for rentals with ambiguous text triggers', () => {
    expect(
      detectTrapClassificationNeeds({
        deal: 'wolse',
        floorInfo: '8/15',
        isShortTermDealCode: false,
        leaseMonths: null,
        rawDescription: '단기 불가, 주방 분리형 원룸, 깔끔한 오피스텔',
      }),
    ).toEqual({
      floorKind: false,
      shortTerm: true,
      partialUnit: true,
    });
  });

  it('never requests rental-only trap classifications for sales or deterministic short-term deals', () => {
    expect(
      detectTrapClassificationNeeds({
        deal: 'sale',
        floorInfo: '8/15',
        isShortTermDealCode: false,
        leaseMonths: null,
        rawDescription: '단기임대 세대분리 부분임대',
      }),
    ).toEqual({
      floorKind: false,
      shortTerm: false,
      partialUnit: false,
    });

    expect(
      detectTrapClassificationNeeds({
        deal: 'wolse',
        floorInfo: '8/15',
        isShortTermDealCode: true,
        leaseMonths: 3,
        rawDescription: '단기임대 3개월',
      }),
    ).toEqual({
      floorKind: false,
      shortTerm: false,
      partialUnit: false,
    });
  });
});

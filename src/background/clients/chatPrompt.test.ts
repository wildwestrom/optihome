import { describe, expect, it } from 'vitest';
import { createEmptySearchCriteria } from '../../shared/domain/criteria';
import type { ViewportSnapshot } from '../../shared/chat/viewportSnapshot';
import { buildChatSystemInstruction } from './chatPrompt';

describe('buildChatSystemInstruction', () => {
  it('establishes the retired 30-year real-estate agent persona, 해요체 tone, and anti-hallucination guardrails', () => {
    const prompt = buildChatSystemInstruction(createEmptySearchCriteria());

    expect(prompt).toContain('30년');
    expect(prompt).toContain('은퇴');
    expect(prompt).toContain('OptiHome');
    expect(prompt).toContain('해요체');
    expect(prompt).toContain('2~4문장');
    expect(prompt).toContain('미끼매물');
    expect(prompt).toContain('전입신고');
    expect(prompt).toContain('법률 자문');
    expect(prompt).toContain('지어내지');
  });

  it('embeds the live viewport snapshot JSON when listings are present', () => {
    const snapshot: ViewportSnapshot = {
      totalListings: 12,
      flaggedCount: 3,
      reachability: { reachable: 8, outOfZone: 3, unknown: 1 },
      requiredIntersectionEmpty: false,
      trapCounts: {
        shortTerm: 1,
        partialUnit: 0,
        substandardFloor: 1,
        highMaintenanceFee: 1,
      },
      cleanStats: {
        amountManwon: { min: 1000, median: 2000, max: 5000 },
        monthlyRentManwon: { min: 50, median: 70, max: 95 },
        maintenanceFeeManwon: { min: 8, median: 10, max: 15 },
      },
      sampleListings: [
        {
          name: '수상한오피스텔',
          housingType: 'officetel',
          deal: 'wolse',
          amountManwon: 500,
          monthlyRentManwon: 40,
          floorSpace: 24,
          floorInfo: '3/10',
          maintenanceFeeManwon: 12,
          reachability: 'reachable',
          traps: [],
          description: '전입신고 불가 근린생활시설 즉시입주',
        },
      ],
    };

    const prompt = buildChatSystemInstruction(createEmptySearchCriteria(), snapshot);

    expect(prompt).toContain('"totalListings":12');
    expect(prompt).toContain('수상한오피스텔');
    expect(prompt).toContain('전입신고 불가 근린생활시설 즉시입주');
  });

  it('notes explicitly when no live viewport listings are loaded yet', () => {
    const emptySnapshot: ViewportSnapshot = {
      totalListings: 0,
      flaggedCount: 0,
      reachability: { reachable: 0, outOfZone: 0, unknown: 0 },
      requiredIntersectionEmpty: false,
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
    };

    const prompt = buildChatSystemInstruction(createEmptySearchCriteria(), emptySnapshot);

    expect(prompt).toContain('불러온 매물 데이터가 없습니다');
  });
});

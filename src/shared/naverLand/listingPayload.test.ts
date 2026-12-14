import { describe, expect, it } from 'vitest';
import {
  isNaverListingPayloadUrl,
  mergeInterceptedListingRecords,
  normalizeNaverListingPayload,
} from './listingPayload';

describe('isNaverListingPayloadUrl', () => {
  it('matches fin.land.naver.com listing and complex API endpoints', () => {
    expect(
      isNaverListingPayloadUrl('https://fin.land.naver.com/front-api/v1/article/list?complexNo=102378'),
    ).toBe(true);
    expect(
      isNaverListingPayloadUrl('https://fin.land.naver.com/front-api/v1/article/basicInfo?articleId=2412345678'),
    ).toBe(true);
    expect(
      isNaverListingPayloadUrl('/front-api/v1/complex/article/list?complexNumber=102378'),
    ).toBe(true);
    expect(
      isNaverListingPayloadUrl('https://fin.land.naver.com/api/articles/complex/102378'),
    ).toBe(true);
  });

  it('ignores unrelated static assets, analytics, and third-party URLs', () => {
    expect(isNaverListingPayloadUrl('https://fin.land.naver.com/_next/static/chunks/app.js')).toBe(
      false,
    );
    expect(isNaverListingPayloadUrl('https://lcs.naver.com/m?u=fin.land.naver.com')).toBe(false);
    expect(isNaverListingPayloadUrl('https://api.traveltimeapp.com/v4/time-map')).toBe(false);
  });
});

describe('normalizeNaverListingPayload', () => {
  it('normalizes a fin.land.naver.com article list payload with coordinates, prices, floor, and trap signals', () => {
    const payload = {
      isSuccess: true,
      result: {
        list: [
          {
            articleNo: '2500112233',
            complexNo: '102378',
            complexName: '헬리오시티',
            realEstateTypeCode: 'A01',
            tradeTypeCode: 'B2',
            dealOrWarrantPrc: '1,000',
            rentPrc: 163,
            area2: 84.9,
            floorInfo: '반지하/5',
            etcFeeAmount: 160000,
            latitude: 37.4979,
            longitude: 127.1072,
            articleFeatureDesc: '세대분리형 부분임대 풀옵션',
            tagList: ['역세권', '부분임대'],
          },
        ],
      },
    };

    const records = normalizeNaverListingPayload(payload);

    expect(records).toHaveLength(1);
    const record = records[0]!;
    expect(record.articleId).toBe('2500112233');
    expect(record.complexId).toBe('102378');
    expect(record.complexName).toBe('헬리오시티');
    expect(record.coordinates).toEqual({ lat: 37.4979, lng: 127.1072 });
    expect(record.listing).toEqual({
      housingType: 'apartment',
      deal: 'wolse',
      amountManwon: 1000,
      monthlyRentManwon: 163,
      floorSpace: 85,
      locationId: 102378,
      leaseMonths: null,
      peerMedianEffective240: null,
    });
    expect(record.floorKind).toBe('basement');
    expect(record.maintenanceFeeManwon).toBe(16);
    expect(record.hasPartialUnitKeyword).toBe(true);
    expect(record.hasShortTermKeyword).toBe(false);
    expect(record.source).toBe('fetch');
  });

  it('parses Korean price strings, rooftop floors, short-term B3 deals, and explicit lease months', () => {
    const payload = {
      result: {
        articleDetail: {
          articleId: 99887766,
          complexNumber: 5544,
          buildingName: '강남오피스텔',
          realEstateTypeName: '오피스텔',
          tradeTypeCode: 'B3',
          warrantPrice: '1억 5,000',
          rentPrice: '90',
          exclusiveArea: '33.1',
          floorInfo: '옥탑/12',
          maintenanceCost: 32,
          lat: '37.5012',
          lng: '127.0396',
          detailDescription: '단기임대 가능 최소 3개월 계약, 풀옵션',
        },
      },
    };

    const records = normalizeNaverListingPayload(payload);

    expect(records).toHaveLength(1);
    const record = records[0]!;
    expect(record.articleId).toBe('99887766');
    expect(record.complexId).toBe('5544');
    expect(record.coordinates).toEqual({ lat: 37.5012, lng: 127.0396 });
    expect(record.listing.housingType).toBe('officetel');
    expect(record.listing.deal).toBe('wolse');
    expect(record.listing.amountManwon).toBe(15000);
    expect(record.listing.monthlyRentManwon).toBe(90);
    expect(record.listing.floorSpace).toBe(33);
    expect(record.listing.leaseMonths).toBe(3);
    expect(record.floorKind).toBe('rooftop');
    expect(record.maintenanceFeeManwon).toBe(32);
    expect(record.hasShortTermKeyword).toBe(true);
  });

  it('inherits parent complex coordinates and complexId when nested articles omit them', () => {
    const payload = {
      result: {
        complexNo: '777111',
        complexName: '래미안',
        latitude: 37.515,
        longitude: 127.055,
        articleList: [
          {
            atclNo: '111',
            rletTpCd: 'A01',
            tradTpCd: 'B1',
            prc: '8억 5,000',
            spc2: 84,
            flrInfo: '12/25',
          },
          {
            atclNo: '222',
            rletTpCd: 'A01',
            tradTpCd: 'A1',
            prc: '15억',
            spc2: 84,
            flrInfo: '15/25',
          },
        ],
      },
    };

    const records = normalizeNaverListingPayload(payload);

    expect(records).toHaveLength(2);
    expect(records[0]!.complexId).toBe('777111');
    expect(records[0]!.coordinates).toEqual({ lat: 37.515, lng: 127.055 });
    expect(records[0]!.listing.deal).toBe('jeonse');
    expect(records[0]!.listing.amountManwon).toBe(85000);
    expect(records[0]!.listing.monthlyRentManwon).toBe(0);
    expect(records[1]!.listing.deal).toBe('sale');
    expect(records[1]!.listing.amountManwon).toBe(150000);
  });

  it('returns an empty array for unrelated or malformed payloads without throwing', () => {
    expect(normalizeNaverListingPayload(null)).toEqual([]);
    expect(normalizeNaverListingPayload({ result: { user: { id: 'abc' } } })).toEqual([]);
    expect(normalizeNaverListingPayload('not-json')).toEqual([]);
  });

  it('normalizes fin.land.naver.com v1 boundedArticles/clusteredArticles payloads with won prices and nested address coordinates', () => {
    const payload = {
      isSuccess: true,
      result: {
        list: [
          {
            representativeArticleInfo: {
              articleNumber: '2665975899',
              articleName: '다가구',
              tradeType: 'B2',
              realEstateType: 'C03',
              spaceInfo: {
                supplySpace: 42.98,
                exclusiveSpace: 38.15,
              },
              articleDetail: {
                articleFeatureDescription: '반지층으로 위치 좋고 착한 2룸',
                floorInfo: 'B1/3',
                floorDetailInfo: { targetFloor: 'B1', totalFloor: '3' },
              },
              address: {
                coordinates: { xCoordinate: 127.0760425, yCoordinate: 37.5362159 },
              },
              priceInfo: {
                dealPrice: 0,
                warrantyPrice: 10000000,
                rentPrice: 450000,
                managementFeeAmount: 180000,
              },
            },
          },
        ],
      },
    };

    const records = normalizeNaverListingPayload(payload);
    expect(records).toHaveLength(1);
    const record = records[0]!;
    expect(record.articleId).toBe('2665975899');
    expect(record.coordinates).toEqual({ lat: 37.5362159, lng: 127.0760425 });
    expect(record.listing.housingType).toBe('house');
    expect(record.listing.deal).toBe('wolse');
    expect(record.listing.amountManwon).toBe(1000);
    expect(record.listing.monthlyRentManwon).toBe(45);
    expect(record.listing.floorSpace).toBe(38);
    expect(record.floorKind).toBe('basement');
    expect(record.maintenanceFeeManwon).toBe(18);
  });

  it('normalizes fin.land.naver.com v1 articleClusters single-article markers with inherited coordinates', () => {
    const payload = {
      isSuccess: true,
      result: {
        totalCount: 1,
        clusters: [
          {
            clusterId: '17/111786/50764',
            coordinates: { xCoordinate: 127.03071177, yCoordinate: 37.55294889 },
            articleCount: 1,
            article: {
              articleNumber: '2662369423',
              realEstateType: 'C02',
              tradeType: 'B2',
              priceInfo: {
                dealPrice: 0,
                warrantyPrice: 4000000,
                rentPrice: 450000,
              },
              spaceInfoDto: {
                supplySpace: 58.4,
                exclusiveSpace: 49.04,
              },
            },
          },
        ],
      },
    };

    const records = normalizeNaverListingPayload(payload);
    expect(records).toHaveLength(1);
    const record = records[0]!;
    expect(record.articleId).toBe('2662369423');
    expect(record.coordinates).toEqual({ lat: 37.55294889, lng: 127.03071177 });
    expect(record.listing.housingType).toBe('villa');
    expect(record.listing.amountManwon).toBe(400);
    expect(record.listing.monthlyRentManwon).toBe(45);
    expect(record.listing.floorSpace).toBe(49);
  });

  it('does not allow a DOM record without floorInfo to overwrite an explicit above-ground floorInfo', () => {
    const fetchRecord = normalizeNaverListingPayload({
      result: {
        list: [
          {
            articleNo: '778899',
            tradeTypeCode: 'B2',
            realEstateTypeCode: 'A02',
            dealOrWarrantPrc: '1,000',
            rentPrc: 80,
            floorInfo: '12/15',
            articleFeatureDesc: '역삼역 도보 3분 지하주차장',
          },
        ],
      },
    })[0]!;

    const merged = mergeInterceptedListingRecords(fetchRecord, {
      ...fetchRecord,
      floorInfo: null,
      floorKind: 'basement',
      source: 'dom',
    });

    expect(merged.floorInfo).toBe('12/15');
    expect(merged.floorKind).toBe('standard');
  });
});

import { describe, expect, it, vi } from 'vitest';
import {
  GeocodingError,
  NAVER_GEOCODE_URL,
  type NaverGeocoderCredentials,
  buildNaverGeocodeRequest,
  geocodeNaverAddress,
  parseNaverGeocodeResponse,
} from './naverGeocoder';

const CREDS: NaverGeocoderCredentials = {
  clientId: 'test-ncp-id',
  clientSecret: 'test-ncp-secret',
};

describe('naverGeocoder', () => {
  it('builds a GET request with encoded Korean query and NCP auth headers', () => {
    const req = buildNaverGeocodeRequest('  강남역  ', CREDS);

    expect(req.url).toBe(`${NAVER_GEOCODE_URL}?query=${encodeURIComponent('강남역')}`);
    expect(req.headers).toEqual({
      'X-NCP-APIGW-API-KEY-ID': 'test-ncp-id',
      'X-NCP-APIGW-API-KEY': 'test-ncp-secret',
      Accept: 'application/json',
    });
  });

  it('throws GeocodingError when credentials are missing', () => {
    expect(() =>
      buildNaverGeocodeRequest('강남역', { clientId: '', clientSecret: 'secret' }),
    ).toThrow(GeocodingError);
  });

  it('parses Naver response mapping x to lng and y to lat', () => {
    const parsed = parseNaverGeocodeResponse('강남역', {
      status: 'OK',
      meta: { totalCount: 1 },
      addresses: [
        {
          roadAddress: '서울특별시 강남구 강남대로 396',
          jibunAddress: '서울특별시 강남구 역삼동 858',
          x: '127.027610',
          y: '37.497942',
        },
      ],
      errorMessage: '',
    });

    expect(parsed).toEqual({
      query: '강남역',
      center: { lat: 37.497942, lng: 127.02761 },
      resolvedAddress: '서울특별시 강남구 강남대로 396',
    });
  });

  it('falls back to jibunAddress when roadAddress is empty', () => {
    const parsed = parseNaverGeocodeResponse('역삼동', {
      status: 'OK',
      addresses: [
        {
          roadAddress: '',
          jibunAddress: '서울특별시 강남구 역삼동',
          x: '127.0365',
          y: '37.5007',
        },
      ],
    });

    expect(parsed.resolvedAddress).toBe('서울특별시 강남구 역삼동');
  });

  it('throws GeocodingError when addresses array is empty', () => {
    expect(() =>
      parseNaverGeocodeResponse('존재하지않는장소', {
        status: 'OK',
        addresses: [],
      }),
    ).toThrow(GeocodingError);
  });

  it('throws GeocodingError when Naver returns an error status', () => {
    expect(() =>
      parseNaverGeocodeResponse('강남역', {
        status: 'INVALID_REQUEST',
        errorMessage: 'invalid query',
      }),
    ).toThrow(/invalid query/);
  });

  it('calls fetch and returns geocoded coordinates end-to-end', async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(
        JSON.stringify({
          status: 'OK',
          addresses: [
            {
              roadAddress: '서울특별시 영등포구 여의대로 108',
              jibunAddress: '서울특별시 영등포구 여의도동 22',
              x: '126.9284',
              y: '37.5259',
            },
          ],
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    );

    const result = await geocodeNaverAddress('여의도역', CREDS, fetchMock);

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [calledUrl, calledInit] = fetchMock.mock.calls[0]!;
    expect(calledUrl).toBe(`${NAVER_GEOCODE_URL}?query=${encodeURIComponent('여의도역')}`);
    expect(calledInit?.method).toBe('GET');
    expect(result.center).toEqual({ lat: 37.5259, lng: 126.9284 });
  });

  it('throws GeocodingError on non-2xx HTTP response', async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(
      new Response('Unauthorized', { status: 401, statusText: 'Unauthorized' }),
    );

    await expect(geocodeNaverAddress('강남역', CREDS, fetchMock)).rejects.toThrow(
      GeocodingError,
    );
  });
});

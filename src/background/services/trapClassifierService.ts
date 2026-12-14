import type { ApiKeys } from '../../shared/config/apiKeys';
import { normalizeProxyBaseUrl } from '../../shared/config/proxy';
import type { FloorKind } from '../../shared/domain/trap';
import type {
  TrapClassificationItemPayload,
  TrapClassificationOutcomePayload,
} from '../../shared/messaging/protocol';
import type { TrapClassificationNeeds } from '../../shared/naverLand/listingSignals';
import {
  type SystemOneChoiceQuestion,
  type SystemOneProvider,
  requestSystemOneChoices,
} from '../clients/systemOne';

export type TrapClassificationItem = TrapClassificationItemPayload;
export type TrapClassificationOutcome = TrapClassificationOutcomePayload;

const MAX_CONCURRENCY = 4;
const MAX_DESCRIPTION_CHARS = 800;

const FLOOR_KIND_QUESTION: SystemOneChoiceQuestion = {
  instructions:
    '이 매물의 실제 거주 공간이 일반 지상층인지, 반지하·지하층인지, 옥탑방인지 판별하세요. ' +
    '지하철역, 지하주차장, 지하상가, 지하 편의점, 공용 루프탑 테라스·라운지 언급은 거주 층이 아니므로 standard로 분류하세요.',
  criteria: {
    standard: '일반 지상층 거주 매물(지하철·지하주차장·공용 루프탑 언급만 있는 경우 포함)',
    basement: '실제 거주 공간이 반지하, 지하층, 지층(B1 등)에 위치한 매물',
    rooftop: '실제 거주 공간이 옥탑 또는 옥탑방인 매물',
  },
};

const SHORT_TERM_QUESTION: SystemOneChoiceQuestion = {
  instructions:
    '이 임대 매물이 1년 미만의 단기임대(무보증·깔세·한달살기·단기가능 등)인지 판별하세요. ' +
    '"단기 불가", "단기 안됨", "1년 이상 계약" 등 단기를 거절하는 문구는 no로 분류하세요.',
  criteria: {
    yes: '단기임대, 무보증 단기, 깔세, 한달살기 또는 1년 미만 단기 계약 매물',
    no: '일반 1년 이상 장기임대 매물이거나 단기임대가 불가능한 매물',
  },
};

const PARTIAL_UNIT_QUESTION: SystemOneChoiceQuestion = {
  instructions:
    '이 매물이 한 세대의 일부만 빌리는 부분임대·세대분리 임대·쉐어하우스·룸쉐어인지 판별하세요. ' +
    '"주방 분리형 원룸", "방·거실 분리", "샤워부스 분리" 같은 내부 구조 설명은 독립 세대이므로 no로 분류하세요.',
  criteria: {
    yes: '부분임대, 세대분리 임대, 쉐어하우스, 룸쉐어 등 타인과 세대를 공유하거나 일부만 임대하는 매물',
    no: '독립된 한 세대 전체를 임대하는 일반 매물(주방 분리형·투룸 구조 등 포함)',
  },
};

function buildQuestions(needs: TrapClassificationNeeds): Record<string, SystemOneChoiceQuestion> {
  const questions: Record<string, SystemOneChoiceQuestion> = {};
  if (needs.floorKind) {
    questions.floor_kind = FLOOR_KIND_QUESTION;
  }
  if (needs.shortTerm) {
    questions.short_term = SHORT_TERM_QUESTION;
  }
  if (needs.partialUnit) {
    questions.partial_unit = PARTIAL_UNIT_QUESTION;
  }
  return questions;
}

function buildItemState(item: TrapClassificationItem): Record<string, unknown> {
  return {
    housingType: item.housingType,
    deal: item.deal,
    floorInfo: item.floorInfo ?? '미표기',
    title: item.title ?? '',
    description: item.rawDescription.slice(0, MAX_DESCRIPTION_CHARS),
  };
}

async function classifySingleItem(
  item: TrapClassificationItem,
  attempts: ReadonlyArray<{ readonly provider: SystemOneProvider; readonly apiKey: string }>,
  proxyBaseUrl: string,
  fetchFn: typeof fetch,
): Promise<TrapClassificationOutcome> {
  const questions = buildQuestions(item.needs);
  if (Object.keys(questions).length === 0) {
    return { articleId: item.articleId };
  }

  const state = buildItemState(item);
  let answers: Record<string, string> | undefined;
  const errors: string[] = [];

  for (const attempt of attempts) {
    try {
      answers = await requestSystemOneChoices(
        {
          provider: attempt.provider,
          apiKey: attempt.apiKey,
          proxyBaseUrl,
          state,
          questions,
        },
        fetchFn,
      );
      break;
    } catch (err) {
      errors.push(err instanceof Error ? err.message : String(err));
    }
  }

  if (!answers) {
    throw new Error(errors.join('; '));
  }

  const outcome: {
    articleId: string;
    floorKind?: FloorKind;
    isShortTerm?: boolean;
    isPartialUnit?: boolean;
  } = { articleId: item.articleId };

  if (item.needs.floorKind) {
    const rawFloor = answers.floor_kind;
    if (rawFloor === 'standard' || rawFloor === 'basement' || rawFloor === 'rooftop') {
      outcome.floorKind = rawFloor;
    }
  }
  if (item.needs.shortTerm) {
    outcome.isShortTerm = answers.short_term === 'yes';
  }
  if (item.needs.partialUnit) {
    outcome.isPartialUnit = answers.partial_unit === 'yes';
  }

  return outcome;
}

export async function classifyListingTrapsWithFallback(
  items: readonly TrapClassificationItem[],
  keys: ApiKeys,
  fetchFn: typeof fetch = fetch,
  proxyBaseUrl?: string,
): Promise<TrapClassificationOutcome[]> {
  if (items.length === 0) {
    return [];
  }

  const liquidKey = keys.LIQUID_API_KEY?.trim() ?? '';
  const jevKey = keys.TYPESAFE_API_KEY?.trim() ?? '';
  const proxy = normalizeProxyBaseUrl(proxyBaseUrl);

  const attempts: Array<{ readonly provider: SystemOneProvider; readonly apiKey: string }> = [];
  if (liquidKey || proxy) {
    attempts.push({ provider: 'liquid', apiKey: liquidKey });
  }
  if (jevKey || proxy) {
    attempts.push({ provider: 'jev', apiKey: jevKey });
  }

  if (attempts.length === 0) {
    throw new Error(
      '분류 모델 API 키(LIQUID_API_KEY 또는 TYPESAFE_API_KEY)가 설정되지 않았습니다.',
    );
  }

  const settled = new Array<TrapClassificationOutcome | null>(items.length).fill(null);
  let lastError: unknown = null;
  let cursor = 0;

  async function worker(): Promise<void> {
    while (cursor < items.length) {
      const index = cursor;
      cursor += 1;
      const item = items[index]!;
      try {
        settled[index] = await classifySingleItem(item, attempts, proxy, fetchFn);
      } catch (err) {
        lastError = err;
      }
    }
  }

  const workerCount = Math.min(MAX_CONCURRENCY, items.length);
  await Promise.all(Array.from({ length: workerCount }, () => worker()));

  const outcomes = settled.filter(
    (entry): entry is TrapClassificationOutcome => entry !== null,
  );
  if (outcomes.length === 0 && lastError) {
    throw lastError;
  }
  return outcomes;
}

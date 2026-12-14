import type { CriteriaPatch, SearchCriteria } from '../../shared/domain/criteria';
import type { Deal } from '../../shared/domain/housing';

export type WizardStepId = 'deal' | 'budget' | 'commute' | 'housingType' | 'wrapUp';

export interface WizardState {
  readonly skippedSteps: readonly WizardStepId[];
  readonly completed: boolean;
}

export interface WizardQuickReply {
  readonly id: string;
  readonly label: string;
  readonly userEcho: string;
  readonly patch?: CriteriaPatch;
  readonly skipStep?: WizardStepId;
  readonly completesWizard?: boolean;
  readonly assistantNote?: string;
}

export interface WizardStep {
  readonly id: WizardStepId;
  readonly prompt: string;
  readonly quickReplies: readonly WizardQuickReply[];
}

export const INITIAL_WIZARD_STATE: WizardState = {
  skippedSteps: [],
  completed: false,
};

export const WIZARD_INTRO_MESSAGE =
  '안녕하세요! 30년 넘게 현장에서 집을 봐온 은퇴 공인중개사 OptiHome예요. 이제는 중개 수수료 욕심 없이 지인 집 같이 봐주는 마음으로, 미끼매물과 숨은 함정부터 꼼꼼히 걸러드릴게요.';

const BUDGET_SKIP_REPLY: WizardQuickReply = {
  id: 'budget-skip',
  label: '예산은 나중에 정할게요',
  userEcho: '예산은 일단 열어두고 볼게요.',
  skipStep: 'budget',
};

function getPrimaryDeal(criteria: SearchCriteria): Deal | null {
  return criteria.deals.length === 1 ? (criteria.deals[0] ?? null) : null;
}

function makeCommutePresetReply(id: string, stationLabel: string): WizardQuickReply {
  return {
    id,
    label: `${stationLabel} 30분 이내`,
    userEcho: `${stationLabel} 대중교통 30분 이내로 보고 있어요.`,
    patch: {
      commutes: {
        upserts: [
          {
            label: stationLabel,
            maxTravelMinutes: 30,
            priority: 'required',
            transportMode: 'publicTransit',
          },
        ],
      },
    },
  };
}

function hasRelevantBudget(criteria: SearchCriteria): boolean {
  const primaryDeal = getPrimaryDeal(criteria);
  const { budget } = criteria;
  if (primaryDeal === 'sale') {
    return budget.maxSale !== null;
  }
  if (primaryDeal === 'jeonse') {
    return budget.maxDeposit !== null;
  }
  if (primaryDeal === 'wolse') {
    return budget.maxDeposit !== null || budget.maxMonthlyRent !== null;
  }
  return (
    budget.maxSale !== null ||
    budget.maxDeposit !== null ||
    budget.maxMonthlyRent !== null
  );
}

function buildBudgetStep(criteria: SearchCriteria): WizardStep {
  const primaryDeal = getPrimaryDeal(criteria);

  if (primaryDeal === 'wolse') {
    return {
      id: 'budget',
      prompt:
        '월세 예산은 어느 정도로 잡으셨어요? (관리비까지 합쳐서 보셔야 나중에 안 놀라요! 직접 입력하셔도 돼요.)',
      quickReplies: [
        {
          id: 'budget-wolse-60',
          label: '보증금 1천 · 월세 60 이하',
          userEcho: '보증금 1천에 월세 60만원 이하로 보고 있어요.',
          patch: {
            budget: {
              maxDeposit: { kind: 'set', value: 1000 },
              maxMonthlyRent: { kind: 'set', value: 60 },
            },
          },
        },
        {
          id: 'budget-wolse-80',
          label: '보증금 2천 · 월세 80 이하',
          userEcho: '보증금 2천에 월세 80만원 이하로 보고 있어요.',
          patch: {
            budget: {
              maxDeposit: { kind: 'set', value: 2000 },
              maxMonthlyRent: { kind: 'set', value: 80 },
            },
          },
        },
        {
          id: 'budget-wolse-100',
          label: '보증금 3천 · 월세 100 이하',
          userEcho: '보증금 3천에 월세 100만원 이하로 보고 있어요.',
          patch: {
            budget: {
              maxDeposit: { kind: 'set', value: 3000 },
              maxMonthlyRent: { kind: 'set', value: 100 },
            },
          },
        },
        BUDGET_SKIP_REPLY,
      ],
    };
  }

  if (primaryDeal === 'sale') {
    return {
      id: 'budget',
      prompt: '매매 예산 상한선은 어느 정도 생각하고 계세요? 원하시는 금액을 직접 적어 주셔도 좋아요.',
      quickReplies: [
        {
          id: 'budget-sale-5eok',
          label: '매매 5억 이하',
          userEcho: '매매 5억 이하로 찾고 있어요.',
          patch: { budget: { maxSale: { kind: 'set', value: 50000 } } },
        },
        {
          id: 'budget-sale-8eok',
          label: '매매 8억 이하',
          userEcho: '매매 8억 이하로 찾고 있어요.',
          patch: { budget: { maxSale: { kind: 'set', value: 80000 } } },
        },
        {
          id: 'budget-sale-12eok',
          label: '매매 12억 이하',
          userEcho: '매매 12억 이하로 찾고 있어요.',
          patch: { budget: { maxSale: { kind: 'set', value: 120000 } } },
        },
        BUDGET_SKIP_REPLY,
      ],
    };
  }

  return {
    id: 'budget',
    prompt: '보증금(전세) 예산은 어느 정도까지 생각하세요? 원하시는 금액을 편하게 적어 주셔도 돼요.',
    quickReplies: [
      {
        id: 'budget-jeonse-2eok',
        label: '보증금 2억 이하',
        userEcho: '전세 보증금 2억 이하로 보고 있어요.',
        patch: { budget: { maxDeposit: { kind: 'set', value: 20000 } } },
      },
      {
        id: 'budget-jeonse-3eok',
        label: '보증금 3억 이하',
        userEcho: '전세 보증금 3억 이하로 보고 있어요.',
        patch: { budget: { maxDeposit: { kind: 'set', value: 30000 } } },
      },
      {
        id: 'budget-jeonse-5eok',
        label: '보증금 5억 이하',
        userEcho: '전세 보증금 5억 이하로 보고 있어요.',
        patch: { budget: { maxDeposit: { kind: 'set', value: 50000 } } },
      },
      BUDGET_SKIP_REPLY,
    ],
  };
}

export function getActiveWizardStep(
  criteria: SearchCriteria,
  state: WizardState,
): WizardStep | null {
  if (state.completed) {
    return null;
  }

  const isSkipped = (id: WizardStepId) => state.skippedSteps.includes(id);

  if (criteria.deals.length === 0 && !isSkipped('deal')) {
    return {
      id: 'deal',
      prompt:
        '먼저 어떤 거래 형태로 찾고 계신가요? 한 문장으로 조건을 한꺼번에 말씀해 주셔도 바로 반영해 드려요.',
      quickReplies: [
        {
          id: 'deal-jeonse',
          label: '전세로 볼래요',
          userEcho: '전세로 찾고 있어요.',
          patch: { deals: { kind: 'set', value: ['jeonse'] } },
        },
        {
          id: 'deal-wolse',
          label: '월세로 볼래요',
          userEcho: '월세로 찾고 있어요.',
          patch: { deals: { kind: 'set', value: ['wolse'] } },
        },
        {
          id: 'deal-sale',
          label: '매매로 볼래요',
          userEcho: '매매로 찾고 있어요.',
          patch: { deals: { kind: 'set', value: ['sale'] } },
        },
      ],
    };
  }

  if (!hasRelevantBudget(criteria) && !isSkipped('budget')) {
    return buildBudgetStep(criteria);
  }

  if (criteria.commutes.length === 0 && !isSkipped('commute')) {
    return {
      id: 'commute',
      prompt:
        '주로 출퇴근·통학하는 목적지가 어디세요? 아래에서 고르거나 "홍대입구역 25분 이내"처럼 직접 입력해 주세요.',
      quickReplies: [
        makeCommutePresetReply('commute-gangnam', '강남역'),
        makeCommutePresetReply('commute-pangyo', '판교역'),
        makeCommutePresetReply('commute-yeouido', '여의도역'),
        {
          id: 'commute-skip',
          label: '통근 조건 없이 볼게요',
          userEcho: '통근 조건은 따로 안 걸고 볼게요.',
          skipStep: 'commute',
        },
      ],
    };
  }

  if (criteria.housingTypes.length === 0 && !isSkipped('housingType')) {
    return {
      id: 'housingType',
      prompt: '어떤 주거 형태를 선호하세요?',
      quickReplies: [
        {
          id: 'housing-apartment',
          label: '아파트 중심',
          userEcho: '아파트 위주로 볼게요.',
          patch: { housingTypes: { kind: 'set', value: ['apartment'] } },
        },
        {
          id: 'housing-officetel',
          label: '오피스텔',
          userEcho: '오피스텔 위주로 볼게요.',
          patch: { housingTypes: { kind: 'set', value: ['officetel'] } },
        },
        {
          id: 'housing-villa',
          label: '빌라·연립',
          userEcho: '빌라·연립 위주로 볼게요.',
          patch: { housingTypes: { kind: 'set', value: ['villa'] } },
        },
        {
          id: 'housing-oneroom',
          label: '원룸(빌라·오피스텔·단독)',
          userEcho: '원룸 위주로 볼게요.',
          patch: {
            housingTypes: { kind: 'set', value: ['villa', 'officetel', 'house'] },
          },
        },
        {
          id: 'housing-skip',
          label: '주거유형 상관없어요',
          userEcho: '주거유형은 가리지 않고 볼게요.',
          skipStep: 'housingType',
        },
      ],
    };
  }

  if (criteria.hideTraps) {
    return null;
  }

  return {
    id: 'wrapUp',
    prompt:
      '기본 조건은 다 잡혔어요! 마지막으로 반지하·옥탑·관리비 꼼수·단기 위장 같은 함정 매물은 제가 기본적으로 가려둘게요. 괜찮으시죠?',
    quickReplies: [
      {
        id: 'wrapup-enable-traps',
        label: '좋아요, 함정 매물 가리고 시작할게요',
        userEcho: '좋아요, 함정 매물 가리고 시작할게요.',
        patch: { hideTraps: true },
        completesWizard: true,
        assistantNote:
          '함정 매물 숨기기를 켜뒀어요. 지도를 둘러보시다가 "이 화면에 수상한 미끼매물 있어?"라고 물어보시면 매물 설명까지 제가 꼼꼼히 짚어드릴게요.',
      },
      {
        id: 'wrapup-opt-out-traps',
        label: '함정 매물도 함께 볼래요',
        userEcho: '함정 매물도 같이 볼게요.',
        patch: { hideTraps: false },
        completesWizard: true,
        assistantNote:
          '알겠어요, 전체 매물을 다 열어둘게요. 위쪽 토글에서 언제든 숨김으로 바꿀 수 있고, 수상해 보이는 매물이 있으면 편하게 물어보세요.',
      },
    ],
  };
}

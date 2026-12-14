import { describe, expect, it } from 'vitest';
import {
  applyCriteriaPatch,
  createEmptySearchCriteria,
  type SearchCriteria,
} from '../../shared/domain/criteria';
import {
  INITIAL_WIZARD_STATE,
  WIZARD_INTRO_MESSAGE,
  getActiveWizardStep,
} from './chatWizard';

describe('chatWizard intake state machine', () => {
  it('starts with the deal step when criteria are empty and provides a warm retired-agent intro', () => {
    expect(WIZARD_INTRO_MESSAGE).toContain('30년');
    expect(WIZARD_INTRO_MESSAGE).toContain('은퇴');

    const step = getActiveWizardStep(createEmptySearchCriteria(), INITIAL_WIZARD_STATE);
    expect(step?.id).toBe('deal');
    expect(step?.quickReplies.map((q) => q.id)).toContain('deal-jeonse');
    expect(step?.quickReplies.map((q) => q.id)).toContain('deal-wolse');
    expect(step?.quickReplies.map((q) => q.id)).toContain('deal-sale');
  });

  it('auto-skips steps already satisfied by URL or free-text criteria', () => {
    const prefilled: SearchCriteria = {
      ...createEmptySearchCriteria(),
      deals: ['jeonse'],
      budget: { maxSale: null, maxDeposit: 40000, maxMonthlyRent: null },
      housingTypes: ['apartment'],
    };

    const step = getActiveWizardStep(prefilled, INITIAL_WIZARD_STATE);
    expect(step?.id).toBe('commute');
  });

  it('tailors budget quick-reply chips to the chosen deal type', () => {
    const wolseCriteria: SearchCriteria = {
      ...createEmptySearchCriteria(),
      deals: ['wolse'],
    };
    const wolseStep = getActiveWizardStep(wolseCriteria, INITIAL_WIZARD_STATE);
    expect(wolseStep?.id).toBe('budget');
    const firstWolsePatch = wolseStep?.quickReplies[0]?.patch;
    expect(firstWolsePatch?.budget?.maxMonthlyRent).toEqual({ kind: 'set', value: 60 });

    const saleCriteria: SearchCriteria = {
      ...createEmptySearchCriteria(),
      deals: ['sale'],
    };
    const saleStep = getActiveWizardStep(saleCriteria, INITIAL_WIZARD_STATE);
    expect(saleStep?.id).toBe('budget');
    const firstSalePatch = saleStep?.quickReplies[0]?.patch;
    expect(firstSalePatch?.budget?.maxSale).toEqual({ kind: 'set', value: 50000 });
  });

  it('walks through all 4 intake steps into wrapUp where default completion enables hideTraps with an opt-out', () => {
    let criteria = createEmptySearchCriteria();
    let state = INITIAL_WIZARD_STATE;

    // 1. Deal -> 전세
    const dealStep = getActiveWizardStep(criteria, state)!;
    expect(dealStep.id).toBe('deal');
    const jeonseReply = dealStep.quickReplies.find((q) => q.id === 'deal-jeonse')!;
    criteria = applyCriteriaPatch(jeonseReply.patch!, criteria);

    // 2. Budget -> 3억 이하
    const budgetStep = getActiveWizardStep(criteria, state)!;
    expect(budgetStep.id).toBe('budget');
    const budgetReply = budgetStep.quickReplies[0]!;
    criteria = applyCriteriaPatch(budgetReply.patch!, criteria);

    // 3. Commute -> skip
    const commuteStep = getActiveWizardStep(criteria, state)!;
    expect(commuteStep.id).toBe('commute');
    const skipCommute = commuteStep.quickReplies.find((q) => q.skipStep === 'commute')!;
    state = { ...state, skippedSteps: [...state.skippedSteps, skipCommute.skipStep!] };

    // 4. HousingType -> 아파트
    const housingStep = getActiveWizardStep(criteria, state)!;
    expect(housingStep.id).toBe('housingType');
    const aptReply = housingStep.quickReplies.find((q) => q.id === 'housing-apartment')!;
    criteria = applyCriteriaPatch(aptReply.patch!, criteria);

    // 5. WrapUp -> default enables hideTraps, opt-out leaves hideTraps false
    const wrapUpStep = getActiveWizardStep(criteria, state)!;
    expect(wrapUpStep.id).toBe('wrapUp');

    const enableTraps = wrapUpStep.quickReplies.find((q) => q.id === 'wrapup-enable-traps')!;
    const optOutTraps = wrapUpStep.quickReplies.find((q) => q.id === 'wrapup-opt-out-traps')!;
    expect(enableTraps.patch).toEqual({ hideTraps: true });
    expect(enableTraps.completesWizard).toBe(true);
    expect(optOutTraps.patch).toEqual({ hideTraps: false });
    expect(optOutTraps.completesWizard).toBe(true);

    // Once completed, no active wizard step remains
    expect(getActiveWizardStep(criteria, { ...state, completed: true })).toBeNull();
    // If hideTraps is already enabled before wrapUp, wizard finishes immediately
    expect(getActiveWizardStep({ ...criteria, hideTraps: true }, state)).toBeNull();
  });
});

import { describe, expect, it } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createInMemoryStorage, getEffectiveApiKeys } from '../shared/config/apiKeys';
import { OptionsApp } from './OptionsApp';

describe('OptionsApp', () => {
  it('pre-seeds dev keys, renders all 5 keys, and lets the user override and reset them', async () => {
    const user = userEvent.setup();
    const storage = createInMemoryStorage();
    const devSeedKeys = {
      GEMINI_API_KEY: 'dev-gemini-key',
      TRAVELTIME_APP_ID: 'dev-tt-app',
      'X-NCP-APIGW-API-KEY-ID': 'dev-naver-id',
    };

    render(<OptionsApp storage={storage} devSeedKeys={devSeedKeys} />);

    const geminiInput = await screen.findByLabelText(/GEMINI_API_KEY/i);
    expect(geminiInput).toHaveValue('dev-gemini-key');
    expect(screen.getByLabelText(/TRAVELTIME_APP_ID/i)).toHaveValue('dev-tt-app');
    expect(screen.getByLabelText(/TRAVELTIME_API_KEY/i)).toHaveValue('');
    expect(screen.getByLabelText(/X-NCP-APIGW-API-KEY-ID/i)).toHaveValue('dev-naver-id');
    expect(screen.getByLabelText(/X-NCP-APIGW-API-KEY$/i)).toHaveValue('');

    // Override GEMINI_API_KEY and TRAVELTIME_API_KEY
    await user.clear(geminiInput);
    await user.type(geminiInput, 'custom-gemini-999');
    await user.type(screen.getByLabelText(/TRAVELTIME_API_KEY/i), 'custom-tt-key');

    await user.click(screen.getByRole('button', { name: /save changes/i }));

    await waitFor(() => {
      expect(screen.getByText(/saved to chrome\.storage\.local/i)).toBeInTheDocument();
    });

    const effective = await getEffectiveApiKeys(storage);
    expect(effective.GEMINI_API_KEY).toBe('custom-gemini-999');
    expect(effective.TRAVELTIME_API_KEY).toBe('custom-tt-key');

    // Reset GEMINI_API_KEY back to dev default
    const resetGeminiBtn = screen.getByRole('button', {
      name: /reset GEMINI_API_KEY to dev default/i,
    });
    await user.click(resetGeminiBtn);

    await waitFor(() => {
      expect(screen.getByLabelText(/GEMINI_API_KEY/i)).toHaveValue('dev-gemini-key');
    });
    expect((await getEffectiveApiKeys(storage)).GEMINI_API_KEY).toBe('dev-gemini-key');

    // Clearing a dev-seeded key still exposes Reset so the user can restore it
    await user.clear(screen.getByLabelText(/TRAVELTIME_APP_ID/i));
    await user.click(screen.getByRole('button', { name: /save changes/i }));

    const resetTtBtn = await screen.findByRole('button', {
      name: /reset TRAVELTIME_APP_ID to dev default/i,
    });
    await user.click(resetTtBtn);

    await waitFor(() => {
      expect(screen.getByLabelText(/TRAVELTIME_APP_ID/i)).toHaveValue('dev-tt-app');
    });
  });
});

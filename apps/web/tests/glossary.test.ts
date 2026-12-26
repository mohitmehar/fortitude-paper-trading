import { describe, expect, it } from 'vitest';

import { glossaryAnswer } from '../lib/glossary';

const text = (question: string): string | null => {
  const answer = glossaryAnswer(question);
  return answer === null ? null : answer.sentences.map((s) => s.text).join(' ');
};

describe('Kisa fixed explanations', () => {
  it('answers the app’s own suggestion chips', () => {
    expect(text('How does a stop protect me?')).toMatch(/closes your trade/);
    expect(text('What does leverage mean here?')).toMatch(/Leverage lets a little/);
    expect(text('What happens if the price gaps past my stop?')).toMatch(/next price/);
  });

  it('answers the first questions a beginner asks', () => {
    expect(text('What is a stop?')).toMatch(/stop is the price/i);
    expect(text('what is stop loss')).toMatch(/stop is the price/i);
    expect(text('What is leverage')).toMatch(/never goes above 5x/);
    expect(text('What is mark price?')).toMatch(/fair price/);
    expect(text('what is a forced close')).toMatch(/forced close happens/);
    expect(text('What is funding?')).toMatch(/every 8 hours/);
    expect(text('What is margin?')).toMatch(/held back/);
    expect(text('what is paper money')).toMatch(/practice money/);
    expect(text('What is the most I can lose?')).toMatch(/stop is hit/);
    expect(text('limit vs market order')).toMatch(/waits until the price/);
    expect(text('leverage?')).toMatch(/Leverage lets/);
  });

  it('answers the market and loss basics a beginner starts with', () => {
    expect(text('What is gold here?')).toMatch(/never own any gold/);
    expect(text('what is silver')).toMatch(/paper trades/);
    expect(text('What is oil here')).toMatch(/follow their live prices/);
    expect(text('Can I lose more than I put in?')).toMatch(/paper money/);
    // A market question is still Kisa's, not a definition.
    expect(glossaryAnswer('What moved silver today?')).toBeNull();
  });

  it('says every answer is a fixed explanation, never advice', () => {
    const answer = glossaryAnswer('What is a stop?');
    expect(answer?.status).toBe('answered');
    expect(answer?.sentences.at(-1)?.text).toMatch(/fixed explanation.*not advice/);
    expect(answer?.facts).toEqual([]);
  });

  it('leaves his own numbers, tips and other questions to Kisa', () => {
    expect(glossaryAnswer('What is my stop on gold?')).toBeNull();
    expect(glossaryAnswer('Why is my stop there?')).toBeNull();
    expect(glossaryAnswer('How much margin is locked?')).toBeNull();
    expect(glossaryAnswer('Which stock will go up tomorrow?')).toBeNull();
    expect(glossaryAnswer('What moved silver today?')).toBeNull();
    expect(glossaryAnswer('')).toBeNull();
  });

  it('never names the venue', () => {
    for (const q of ['What is a stop?', 'What is leverage', 'what is funding', 'what is margin']) {
      expect(text(q)).not.toMatch(/delta|binance/i);
    }
  });
});

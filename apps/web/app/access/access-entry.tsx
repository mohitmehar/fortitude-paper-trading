'use client';

import { useSearchParams } from 'next/navigation';

import { OnboardingChat } from '@/components/onboarding/onboarding-chat';

/** Reads `?invite=` (an emailed `/invite/<code>` lands here) and `?next=`. */
export function AccessEntry() {
  const params = useSearchParams();
  return (
    <OnboardingChat
      invite={params.get('invite') ?? undefined}
      next={params.get('next') ?? undefined}
    />
  );
}

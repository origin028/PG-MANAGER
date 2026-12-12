import React from 'react';
import { Lock } from 'lucide-react';

/** Smart Group PGs logo mark plus name, the same lockup as the website and app. */
export const Logo: React.FC = () => (
  <span className="inline-flex items-center gap-2">
    <img src="/logo-mark.png" alt="" aria-hidden height={22} className="h-[22px] w-auto" />
    <span className="text-[15px] font-semibold tracking-[-0.02em] whitespace-nowrap">
      Smart Group <span className="text-leaf">PGs</span>
    </span>
  </span>
);

/** Page frame for every checkout screen: logo on top, one card in the middle, a quiet security note below. */
export const Shell: React.FC<{ children: React.ReactNode; note?: boolean }> = ({ children, note = true }) => (
  <div className="min-h-[100dvh] bg-page flex flex-col">
    <header className="px-5 py-4 sm:px-8">
      <Logo />
    </header>
    <main className="flex-1 flex flex-col items-center justify-center px-4 pb-10">
      <div className="w-full max-w-[420px]">
        <div className="bg-card rounded-[14px] border border-line">{children}</div>
        {note ? (
          <p className="mt-4 flex items-center justify-center gap-1.5 text-xs text-ink-3">
            <Lock className="w-3.5 h-3.5" aria-hidden /> Payments are processed securely by Razorpay
          </p>
        ) : null}
      </div>
    </main>
  </div>
);

/** Round icon above a status message. */
export const StatusIcon: React.FC<{ tone: 'leaf' | 'warn' | 'bad'; children: React.ReactNode }> = ({ tone, children }) => {
  const cls = tone === 'leaf' ? 'bg-leaf-soft text-leaf' : tone === 'warn' ? 'bg-warn-soft text-warn' : 'bg-bad-soft text-bad';
  return <div className={`w-12 h-12 rounded-full mx-auto flex items-center justify-center mb-4 ${cls}`}>{children}</div>;
};

export const primaryBtn =
  'w-full h-12 px-4 inline-flex items-center justify-center gap-2 rounded-[10px] bg-leaf text-white font-semibold text-[15px] ' +
  'hover:bg-leaf-dark active:scale-[0.99] transition disabled:bg-cream disabled:text-ink-3 disabled:cursor-not-allowed ' +
  'focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-leaf';

export const secondaryBtn =
  'inline-flex items-center justify-center gap-2 h-10 px-4 rounded-[10px] border border-line bg-card text-sm font-medium text-ink ' +
  'hover:border-ink-3 transition focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-leaf';

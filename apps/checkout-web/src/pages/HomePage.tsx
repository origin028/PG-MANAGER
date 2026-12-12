import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowRight } from 'lucide-react';
import { Shell, primaryBtn } from '../components/Shell';

export const HomePage: React.FC = () => {
  const [token, setToken] = useState('');
  const navigate = useNavigate();

  const handleGo = (e: React.FormEvent) => {
    e.preventDefault();
    if (token.trim()) {
      navigate(`/pay/${encodeURIComponent(token.trim())}`);
    }
  };

  return (
    <Shell>
      <div className="p-6 sm:p-7">
        <h1 className="text-[26px] leading-8 font-bold tracking-[-0.02em]">Pay your rent</h1>
        <p className="mt-2 text-[15px] leading-6 text-ink-3">
          Your PG sends you a payment link by SMS or WhatsApp. Open it to see your bill and pay. If you only have the code from the link, enter it here.
        </p>

        <form onSubmit={handleGo} className="mt-6">
          <label htmlFor="token" className="block text-sm font-semibold text-ink mb-1.5">
            Payment code
          </label>
          <input
            id="token"
            type="text"
            autoComplete="off"
            spellCheck={false}
            placeholder="e.g. demo-token"
            value={token}
            onChange={(e) => setToken(e.target.value)}
            className="w-full h-12 px-3.5 rounded-[10px] border border-line bg-card text-base font-mono placeholder:text-ink-3/70 focus:outline-none focus:border-leaf focus:ring-[3px] focus:ring-leaf-soft"
          />
          <button type="submit" disabled={!token.trim()} className={`${primaryBtn} mt-3`}>
            <span>Continue</span>
            <ArrowRight className="w-4 h-4" aria-hidden />
          </button>
        </form>

        <div className="mt-6 pt-5 border-t border-line">
          <p className="text-xs text-ink-3 mb-2">Try the demo</p>
          <button
            onClick={() => navigate('/pay/demo-checkout-token')}
            className="text-xs h-8 px-3 rounded-lg bg-cream hover:bg-line text-ink-2 font-mono transition-colors"
          >
            /pay/demo-checkout-token
          </button>
        </div>
      </div>
    </Shell>
  );
};

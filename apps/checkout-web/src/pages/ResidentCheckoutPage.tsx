import React, { useEffect, useState, useRef } from 'react';
import { useParams } from 'react-router-dom';
import { AlertCircle, Clock, CheckCircle2, ShieldCheck, RefreshCw } from 'lucide-react';
import { Shell, StatusIcon, primaryBtn, secondaryBtn } from '../components/Shell';
import { PublicCheckoutDetails, APIResponse } from '../types/payment';
import { loadRazorpayScript } from '../utils/razorpay';

export const ResidentCheckoutPage: React.FC = () => {
  const { token } = useParams<{ token: string }>();

  const [loading, setLoading] = useState<boolean>(true);
  const [details, setDetails] = useState<PublicCheckoutDetails | null>(null);
  const [errorStatus, setErrorStatus] = useState<number | null>(null);
  const [errorMessage, setErrorMessage] = useState<string>('');
  const [isProcessing, setIsProcessing] = useState<boolean>(false);
  const [paymentCompleted, setPaymentCompleted] = useState<boolean>(false);

  // Prevent multiple simultaneous clicks opening Razorpay modal
  const checkoutLock = useRef<boolean>(false);

  const fetchCheckoutDetails = async () => {
    if (!token) {
      setErrorStatus(400);
      setErrorMessage('Missing payment token in URL.');
      setLoading(false);
      return;
    }

    try {
      setLoading(true);
      setErrorStatus(null);
      setErrorMessage('');

      // Base API URL: when VITE_API_BASE_URL is not provided, defaults to empty string ""
      // so relative requests (/api/v1/...) work with reverse proxies routing /api to the backend.
      const rawBaseUrl = import.meta.env.VITE_API_BASE_URL || '';
      const baseUrl = rawBaseUrl.replace(/\/+$/, '');
      const res = await fetch(`${baseUrl}/api/v1/payments/links/${encodeURIComponent(token || '')}/checkout`);
      const body: APIResponse<PublicCheckoutDetails> | null = await res.json().catch(() => null);

      if (!res.ok) {
        setErrorStatus(res.status);
        const msg = body?.error?.message || body?.message || `Unable to load payment details (${res.status}).`;
        setErrorMessage(msg);
        return;
      }

      if (body?.data) {
        setDetails(body.data);
      } else {
        setErrorStatus(res.status);
        setErrorMessage('Invalid response from payment server.');
      }
    } catch (err: any) {
      if (err?.name === 'AbortError') return;
      setErrorStatus(0); // Network error
      setErrorMessage('Unable to connect to payment server. Please check your network connection.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    let active = true;
    if (active) fetchCheckoutDetails();
    return () => { active = false; };
  }, [token]);

  const handlePayNow = async () => {
    if (!details || checkoutLock.current || isProcessing) return;

    checkoutLock.current = true;
    setIsProcessing(true);
    setErrorMessage('');

    try {
      const scriptLoaded = await loadRazorpayScript();
      if (!scriptLoaded) {
        alert('Failed to load secure Razorpay checkout SDK. Please check your internet connection and try again.');
        setIsProcessing(false);
        checkoutLock.current = false;
        return;
      }

      const options = {
        key: details.key_id,
        amount: details.amount_paise,
        currency: details.currency,
        name: details.property_name,
        description: `Rent payment for Room ${details.room_number} (${details.billing_month})`,
        order_id: details.gateway_order_id,
        handler: function () {
          // Client-side UI acknowledgment only: server webhook is the authority
          setPaymentCompleted(true);
          setIsProcessing(false);
          checkoutLock.current = false;
        },
        modal: {
          ondismiss: function () {
            setIsProcessing(false);
            checkoutLock.current = false;
          },
        },
        theme: {
          color: '#23684a', // Smart Group PGs leaf green
        },
      };

      const rzp = new window.Razorpay(options);
      rzp.on('payment.failed', function (response: any) {
        const desc = response?.error?.description || 'Payment was not completed. Please try again.';
        setErrorMessage(desc);
        setIsProcessing(false);
        checkoutLock.current = false;
      });
      rzp.open();
    } catch (err: any) {
      setErrorMessage(err?.message || 'Unable to open payment checkout. Please try again.');
      setIsProcessing(false);
      checkoutLock.current = false;
    }
  };

  // 1. Loading State
  if (loading) {
    return (
      <Shell note={false}>
        <div className="p-6 sm:p-7 animate-pulse" aria-busy="true" aria-label="Loading your bill">
          <div className="h-4 w-28 rounded bg-cream" />
          <div className="mt-3 h-9 w-40 rounded bg-cream" />
          <div className="mt-6 space-y-3">
            <div className="h-4 rounded bg-cream" />
            <div className="h-4 rounded bg-cream" />
            <div className="h-4 w-2/3 rounded bg-cream" />
          </div>
          <div className="mt-6 h-12 rounded-[10px] bg-cream" />
        </div>
      </Shell>
    );
  }

  // 2. Error States (Expired, Invalid, Already Paid, Network Error)
  if (errorStatus !== null || !details) {
    const isExpired = errorStatus === 409 && errorMessage.toLowerCase().includes('expired');
    const isAlreadyPaid = errorStatus === 409 && errorMessage.toLowerCase().includes('already');
    const isNotFound = errorStatus === 404;

    return (
      <Shell note={false}>
        <div className="p-6 sm:p-7 text-center">
          <StatusIcon tone={isAlreadyPaid ? 'leaf' : isExpired ? 'warn' : 'bad'}>
            {isAlreadyPaid ? <CheckCircle2 className="w-6 h-6" /> : isExpired ? <Clock className="w-6 h-6" /> : <AlertCircle className="w-6 h-6" />}
          </StatusIcon>

          <h1 className="text-xl font-semibold tracking-[-0.01em] mb-1.5">
            {isAlreadyPaid
              ? 'Payment Already Received'
              : isExpired
              ? 'Payment Link Expired'
              : isNotFound
              ? 'Invalid Payment Link'
              : 'Payment Unavailable'}
          </h1>

          <p className="text-ink-3 text-[15px] leading-6 mb-6">
            {errorMessage || 'This payment link cannot be accessed at this time. Please contact your PG manager.'}
          </p>

          {isAlreadyPaid ? null : (
            <button onClick={fetchCheckoutDetails} className={secondaryBtn}>
              <RefreshCw className="w-4 h-4" aria-hidden /> Retry
            </button>
          )}
          {isExpired || isNotFound ? <p className="mt-4 text-xs text-ink-3">Ask your PG to send you a new payment link.</p> : null}
        </div>
      </Shell>
    );
  }

  // 3. Pending Settlement State (Shown after Razorpay modal completes)
  if (paymentCompleted) {
    return (
      <Shell>
        <div className="p-6 sm:p-7 text-center">
          <StatusIcon tone="leaf"><ShieldCheck className="w-6 h-6" /></StatusIcon>

          <h1 className="text-xl font-semibold tracking-[-0.01em] mb-1.5">Payment Verification in Progress</h1>
          <p className="text-ink-3 text-[15px] leading-6 mb-6">
            Your transaction has been submitted to the gateway. Our system is verifying the webhook notification to update your invoice and issue your official receipt.
          </p>

          <dl className="rounded-[10px] border border-line divide-y divide-line text-left text-sm mb-6">
            <div className="flex justify-between gap-4 px-4 py-3">
              <dt className="text-ink-3">Invoice</dt>
              <dd className="font-medium font-mono text-xs self-center">{details.invoice_number}</dd>
            </div>
            <div className="flex justify-between gap-4 px-4 py-3">
              <dt className="text-ink-3">Amount</dt>
              <dd className="font-semibold tabular-nums">₹{Number(details.amount).toFixed(2)}</dd>
            </div>
          </dl>

          <button
            onClick={() => {
              setPaymentCompleted(false);
              fetchCheckoutDetails();
            }}
            className={primaryBtn}
          >
            Refresh Status
          </button>
        </div>
      </Shell>
    );
  }

  // 4. Default Ready to Pay State
  const formattedAmount = Number(details.amount).toLocaleString('en-IN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });

  const expiresDate = new Date(details.expires_at);

  return (
    <Shell>
      <div className="p-6 sm:p-7">
        <p className="text-sm text-ink-3">{details.property_name}</p>
        <h1 className="sr-only">Pay rent to {details.property_name}</h1>

        <p className="mt-5 text-sm font-medium text-ink-2">Amount due</p>
        <div className="text-[40px] leading-[44px] font-bold tracking-[-0.03em] tabular-nums">₹{formattedAmount}</div>

        <dl className="mt-6 divide-y divide-line border-y border-line text-[15px]">
          <div className="flex items-center justify-between gap-4 py-3">
            <dt className="text-ink-3">Room</dt>
            <dd className="font-medium">{details.room_number}</dd>
          </div>
          <div className="flex items-center justify-between gap-4 py-3">
            <dt className="text-ink-3">Bill for</dt>
            <dd className="font-medium">{details.billing_month}</dd>
          </div>
          <div className="flex items-center justify-between gap-4 py-3">
            <dt className="text-ink-3">Invoice</dt>
            <dd className="font-mono text-xs font-medium">{details.invoice_number}</dd>
          </div>
          <div className="flex items-center justify-between gap-4 py-3">
            <dt className="text-ink-3">Link valid until</dt>
            <dd className="font-medium tabular-nums">{expiresDate.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</dd>
          </div>
        </dl>

        {errorMessage ? <p role="alert" className="mt-5 text-[15px] leading-6 text-bad">{errorMessage}</p> : null}

        <button
          onClick={handlePayNow}
          disabled={isProcessing}
          data-testid="pay-now-button"
          className={`${primaryBtn} mt-6`}
        >
          {isProcessing ? (
            <>
              <RefreshCw className="w-5 h-5 animate-spin" aria-hidden />
              <span>Opening checkout</span>
            </>
          ) : (
            <span>Pay ₹{formattedAmount}</span>
          )}
        </button>
        <p className="mt-3 text-center text-xs text-ink-3">UPI, cards and net banking</p>
      </div>
    </Shell>
  );
};

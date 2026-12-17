import { finishCheckout } from '@/lib/checkout';
import { useEffect } from 'react';
import { useSearchParams, Link } from 'react-router-dom';
import { CheckCircle2, ShoppingBag, FileText, Loader2, XCircle } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardFooter, CardHeader, CardTitle } from '@/components/ui/card';
import { useFetchOrderDetails, useVerifyPayment } from '@/api/payment.api';
import { useQueryClient } from '@tanstack/react-query';

export default function PaymentSuccess() {
  const [searchParams] = useSearchParams();
  const queryClient = useQueryClient();

  const orderId = searchParams.get('order_id') || searchParams.get('orderId') || '';
  const validId = /^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(orderId);
  const { data: verifyData, isLoading: isVerifying, refetch, isError } = useVerifyPayment(orderId, validId);
  const settled = validId && !isError && verifyData?.status === 'SUCCESS' && !verifyData.sync_pending;
  const { data: orderDetails, isLoading: isOrderLoading, refetch: refreshOrder } =
    useFetchOrderDetails(orderId, !!settled);
  const confirmed = settled && ['confirmed', 'shipped', 'delivered'].includes(orderDetails?.status ?? '');

  useEffect(() => {
    if (validId && !isError && (verifyData?.status === 'SUCCESS' || verifyData?.status === 'FAILED')) {
      finishCheckout(orderId);
    }
    if (settled) {
      queryClient.invalidateQueries({ queryKey: ['user-order-history'] });
      queryClient.invalidateQueries({ queryKey: ['cart'] });
    }
  }, [settled, queryClient, verifyData?.status, validId, isError, orderId]);

  if (isVerifying || isOrderLoading) {
    return (
      <div className="container mx-auto px-4 py-16 flex justify-center items-center min-h-[70vh]">
        <Card className="max-w-md w-full border-violet-500/20 shadow-lg text-center p-6">
          <CardHeader className="pt-8">
            <div className="mx-auto w-16 h-16 bg-violet-500/10 text-violet-500 rounded-full flex items-center justify-center mb-4">
              <Loader2 className="w-10 h-10 animate-spin" />
            </div>
            <CardTitle className="text-2xl font-bold text-violet-600 dark:text-violet-400">
              Verifying Payment...
            </CardTitle>
            <p className="text-sm text-muted-foreground mt-1">
              Please wait while we confirm your payment status with Cashfree.
            </p>
          </CardHeader>
        </Card>
      </div>
    );
  }

  if (validId && !confirmed && verifyData?.status !== 'FAILED') {
    const review = orderDetails?.status === 'payment_review';
    const paid = verifyData?.status === 'SUCCESS';
    return (
      <div className="container mx-auto max-w-lg px-4 py-16">
        <Card className="text-center p-6">
          <CardTitle>{review ? 'Payment received · Order under review' :
            paid ? 'Payment received · Confirming your order' :
            isError ? 'Payment status unavailable' : 'Payment pending'}</CardTitle>
          <p className="text-sm text-muted-foreground">
            {review ? 'Stock was unavailable when payment arrived. Contact support with your order ID.' :
              'Please check again before starting another payment. Your cart will update after confirmation.'}
          </p>
          <p className="font-mono text-sm break-all">{orderId}</p>
          <Button onClick={() => settled ? refreshOrder() : refetch()}>Check again</Button>
        </Card>
      </div>
    );
  }

  if (!confirmed) {
    return (
      <div className="container mx-auto px-4 py-16 flex justify-center items-center min-h-[70vh]">
        <Card className="max-w-md w-full border-destructive/20 shadow-lg text-center p-6">
          <CardHeader className="pt-8">
            <div className="mx-auto w-16 h-16 bg-destructive/10 text-destructive rounded-full flex items-center justify-center mb-4">
              <XCircle className="w-10 h-10" />
            </div>
            <CardTitle className="text-2xl font-bold text-destructive">
              {validId ? "Payment unsuccessful" : "Invalid order link"}
            </CardTitle>
            <p className="text-sm text-muted-foreground mt-1">
              {validId ? "This payment session has ended. Return to your cart to start a new checkout." :
                "Open your order history to check your latest payment."}
            </p>
          </CardHeader>

          <CardContent className="space-y-4 py-4 text-left">
            <div className="bg-muted/40 rounded-lg p-4 space-y-2 text-sm border border-border/50">
              <div className="flex justify-between">
                <span className="text-muted-foreground">Order ID:</span>
                <span className="font-medium font-mono">{orderId || 'N/A'}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-muted-foreground">Status:</span>
                <span className="font-bold text-destructive uppercase">{verifyData?.status || orderDetails?.payment_status || 'PENDING'}</span>
              </div>
            </div>
            <p className="text-xs text-muted-foreground leading-relaxed text-center">
              If you were charged, contact support with your order ID before trying again.
            </p>
          </CardContent>

          <CardFooter className="flex flex-col sm:flex-row gap-3 pb-8">
            <Button asChild variant="outline" className="w-full">
              <Link to="/cart">
                <ShoppingBag className="mr-2 h-4 w-4" /> Return to cart
              </Link>
            </Button>
            <Button asChild className="w-full">
              <Link to="/">
                <FileText className="mr-2 h-4 w-4" /> Go to Homepage
              </Link>
            </Button>
          </CardFooter>
        </Card>
      </div>
    );
  }

  return (
    <div className="container mx-auto px-4 py-16 flex justify-center items-center min-h-[70vh]">
      <Card className="max-w-md w-full border-emerald-500/20 shadow-lg text-center">
        <CardHeader className="pt-8">
          <div className="mx-auto w-16 h-16 bg-emerald-500/10 text-emerald-500 rounded-full flex items-center justify-center mb-4">
            <CheckCircle2 className="w-10 h-10" />
          </div>
          <CardTitle className="text-2xl font-bold text-emerald-600 dark:text-emerald-400">
            Payment Successful!
          </CardTitle>
          <p className="text-sm text-muted-foreground mt-1">
            Thank you for your order. Your transaction has been confirmed.
          </p>
        </CardHeader>

        <CardContent className="space-y-4 py-4 text-left">
          <div className="bg-muted/40 rounded-lg p-4 space-y-2 text-sm border border-border/50">
            <div className="flex justify-between">
              <span className="text-muted-foreground">Order ID:</span>
              <span className="font-medium font-mono">{orderId || 'N/A'}</span>
            </div>
            {orderDetails?.order_number && (
              <div className="flex justify-between">
                <span className="text-muted-foreground">Order Number:</span>
                <span className="font-medium font-mono">{orderDetails.order_number}</span>
              </div>
            )}
            {(verifyData?.transaction_id) && (
              <div className="flex justify-between">
                <span className="text-muted-foreground">Transaction ID:</span>
                <span className="font-medium font-mono">{verifyData?.transaction_id}</span>
              </div>
            )}
            <div className="flex justify-between pt-2 border-t border-border/50">
              <span className="text-muted-foreground font-semibold">Total Amount:</span>
              <span className="font-bold text-base text-foreground">
                â‚¹{orderDetails?.total_amount ? Number(orderDetails.total_amount).toFixed(2) : 'Paid'}
              </span>
            </div>
          </div>
        </CardContent>

        <CardFooter className="flex flex-col sm:flex-row gap-3 pb-8">
          <Button asChild variant="outline" className="w-full">
            <Link to="/products">
              <ShoppingBag className="mr-2 h-4 w-4" /> Continue Shopping
            </Link>
          </Button>
          <Button asChild className="w-full">
            <Link to="/">
              <FileText className="mr-2 h-4 w-4" /> Return Home
            </Link>
          </Button>
        </CardFooter>
      </Card>
    </div>
  );
}

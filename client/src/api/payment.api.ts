import { useMutation, useQueryClient, useQuery } from "@tanstack/react-query";
import { checkoutIdentity } from "@/lib/checkout";
import { useAppSelector } from "@/hooks/hooks";
import { axiosClient } from "./axiosClient";
import { AxiosError } from "axios";
import { toast } from "sonner";
import type {
  IOrderCreatePayload,
  IOrderCreateResponse,
  IOrderResponse,
  IOrderSummary,
  OrderSummaryResponse,
  OrderQueryParams,
  UserTotalRevenue,
} from "@/types/order";

interface ApiErrorResponse {
  message?: string;
  detail?: string;
  error?: string;
}

interface TotalOrdersResponse {
  total_orders: number;
}

interface TotalRevenueResponse {
  total_revenue: number;
}

/**
  POST /orders - Create order and initiate Cashfree session
 */
export const createOrder = async (
  payload: IOrderCreatePayload, userId: string
): Promise<IOrderCreateResponse> => {
  const identity = await checkoutIdentity(userId, payload);
  try {
    const { data } = await axiosClient.post<IOrderCreateResponse>("/orders", payload, {
      headers: { "Idempotency-Key": identity.key },
    });
    identity.remember(data.order.id);
    return data;
  } catch (error) {
    // Preserve the key on timeouts and 5xx responses where the order may already exist.
    if (error instanceof AxiosError && [404, 409, 422].includes(error.response?.status ?? 0)) {
      identity.discard();
    }
    throw error;
  }
};

/**
  GET /orders/:id - Fetch details of an order
 */
export const getOrderDetails = async (orderId: string): Promise<IOrderResponse> => {
  const response = await axiosClient.get<IOrderResponse>(`/orders/${orderId}`);
  return response.data;
};

/**
  TanStack Query Hook: useCheckout
  Executes order creation + Cashfree checkout redirect
 */
export const useCheckout = () => {
  const userId = useAppSelector(state => state.auth.user?.id);
  const queryClient = useQueryClient();

  return useMutation<IOrderCreateResponse, Error, IOrderCreatePayload>({
    mutationFn: async (payload: IOrderCreatePayload) => {
      if (!userId) throw new Error("Sign in to continue checkout.");
      return createOrder(payload, userId);
    },
    onMutate: () => {
      toast.loading("Redirecting to Secure Payment...", { id: "checkout-toast" });
    },
    onSuccess: async (data: IOrderCreateResponse) => {
      toast.dismiss("checkout-toast");
      
      const paymentSessionId = data.payment_session_id;
      const paymentMode = data.payment_mode || "sandbox";

      if (paymentSessionId) {
        toast.success("Order created! Opening Cashfree Payment Gateway...");
        try {
          const cashfree = (window as any).Cashfree({
            mode: paymentMode,
          });
          
          await cashfree.checkout({
            paymentSessionId: paymentSessionId,
            redirectTarget: "_self",
          });
        } catch (error) {
          console.error("Cashfree SDK initialization/checkout error:", error);
          toast.error("Failed to initialize Cashfree Payment Gateway. Please try again.");
        }
      } else {
        window.location.assign("/order-confirmation?order_id=" + encodeURIComponent(data.order.id));
      }

      queryClient.invalidateQueries({ queryKey: ["cart"] });
      queryClient.invalidateQueries({ queryKey: ["orders"] });
    },
    onError: (error) => {
      toast.dismiss("checkout-toast");
      if (!(error instanceof AxiosError)) {
        toast.error(error.message);
        return;
      }
      const ref = error.response?.headers["x-request-id"];
      const support = typeof ref === "string" && /^[0-9a-f]{32}$/.test(ref)
        ? { description: "Support reference: " + ref } : undefined;
      if (error.response?.status === 503 || !error.response) {
        toast.error("Checkout could not be reached. Retry with the same details to resume safely.", support);
        return;
      }
      const errorMessage =
        error.response?.data?.detail ||
        error.response?.data?.message ||
        error.response?.data?.error ||
        error.message ||
        "Something went wrong while processing your order.";
      toast.error(typeof errorMessage === "string" ? errorMessage : "Check your shipping details and cart quantities.", support);
    },
  });
};

/**
  TanStack Query Hook: Fetch Order Details
 */
export const useFetchOrderDetails = (orderId: string, enabled: boolean = true) => {
  return useQuery<IOrderResponse, AxiosError<ApiErrorResponse>>({
    queryKey: ["orderDetails", orderId],
    queryFn: () => getOrderDetails(orderId),
    enabled: !!orderId && enabled,
    refetchOnWindowFocus: false,
  });
};

/**
  POST /payments/verify/:orderId - Verify and sync payment status with Cashfree
 */
interface Verification {
  status: "PENDING" | "SUCCESS" | "FAILED";
  sync_pending: boolean;
  transaction_id?: string;
}

export const verifyPayment = async (orderId: string): Promise<Verification> => {
  const response = await axiosClient.post(`/payments/verify/${orderId}`);
  return response.data;
};

/**
  TanStack Query Hook: Verify Payment
 */
export const useVerifyPayment = (orderId: string, enabled: boolean = true) => {
  return useQuery<Verification, AxiosError<ApiErrorResponse>>({
    queryKey: ["verifyPayment", orderId],
    queryFn: () => verifyPayment(orderId),
    enabled: !!orderId && enabled,
    refetchOnWindowFocus: false,
    retry: 1,
    refetchInterval: ({ state }) => {
      if (state.error || state.dataUpdateCount >= 30) return false;
      if (state.data?.status === "PENDING") return 6000;
      return state.data?.sync_pending ? 3000 : false;
    },
  });
};


export const useGetTotalOrders = () => {
  return useQuery<TotalOrdersResponse | null, AxiosError<ApiErrorResponse>>({
    queryKey: ["totalOrders"],
    queryFn: async () => {
      const response = await axiosClient.get("/orders/total-orders");
      return response.data;
    },
    staleTime: Infinity,
    gcTime: 10 * 60 * 1000,
    refetchOnMount: false,
    refetchOnWindowFocus: false,
  });
}


export const useGetTotalRevenue = () => {
  return useQuery<TotalRevenueResponse | null, AxiosError<ApiErrorResponse>>({
    queryKey: ["totalRevenue"],
    queryFn: async () => {
      const response = await axiosClient.get("/payments/total-revenue");
      return response.data;
    },
    staleTime: Infinity,
    gcTime: 10 * 60 * 1000,
    refetchOnMount: false,
    refetchOnWindowFocus: false,
  });
}


export const useGetLatestOrders = () => {
  return useQuery<IOrderSummary[], AxiosError<ApiErrorResponse>>({
    queryKey: ["latestOrders"],
    queryFn: async () => {
      const response = await axiosClient.get("/orders/admin/lastest-orders");
      return response.data;
    },
    staleTime: 5 * 60 * 1000,
    gcTime: 10 * 60 * 1000,
    refetchOnMount: false,
    refetchOnWindowFocus: false,
  })
}


export const useGetOrderSummary = (params: OrderQueryParams) => {
  return useQuery<OrderSummaryResponse, AxiosError<ApiErrorResponse>>({
    queryKey: ["orderSummary", params],

    queryFn: async () => {
      const response = await axiosClient.get("/orders/admin/summary", { params });
      return response.data;
    },

    staleTime: 5 * 60 * 1000,
    gcTime: 10 * 60 * 1000,
    refetchOnMount: false,
    refetchOnWindowFocus: false,

    placeholderData: (previousData) => previousData,
  })
}

export const useRevenueOverview = () => {
  return useQuery({
    queryKey: ["revenue-overview"],
    queryFn: async () => {
      const response = await axiosClient.get("/payments/admin/revenue-overview");
      return response.data;
    },
    staleTime: 5 * 60 * 1000,
    gcTime: 10 * 60 * 1000,
    refetchOnMount: false,
    refetchOnWindowFocus: false,
  })
}


export const useGetUserSpendingAnalytics = () => {
  return useQuery<UserTotalRevenue | null, AxiosError<ApiErrorResponse>>({
    queryKey: ["user-spending-analytics"],
    queryFn: async () => {
      const response = await axiosClient.get("/payments/user-total-revenue");
      return response.data;
    },
    staleTime: 5 * 60 * 1000,
    gcTime: 10 * 60 * 1000,
    refetchOnMount: false,
    refetchOnWindowFocus: false,
  })
}


export const useGetUserPaymentSummary = () => {
  return useQuery({
    queryKey: ["user-payment-summary"],
    queryFn: async () => {
      const response = await axiosClient.get("/payments/user-revenue-summary");
      return response.data;
    },
    staleTime: 5 * 60 * 1000,
    gcTime: 10 * 60 * 1000,
    refetchOnMount: false,
    refetchOnWindowFocus: false,
  })
}

import type { IMockOrder } from "@/data/mockProfileData";

export const getUserOrderHistory = async (): Promise<IMockOrder[]> => {
  const response = await axiosClient.get<IMockOrder[]>("/orders/history");
  return response.data;
};

export const useGetUserOrderHistory = () => {
  return useQuery<IMockOrder[], AxiosError<ApiErrorResponse>>({
    queryKey: ["user-order-history"],
    queryFn: getUserOrderHistory,
    staleTime: 2 * 60 * 1000,
    gcTime: 5 * 60 * 1000,
    refetchOnMount: true,
    refetchOnWindowFocus: false,
  });
};

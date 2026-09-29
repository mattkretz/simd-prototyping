/* SPDX-License-Identifier: GPL-3.0-or-later WITH GCC-exception-3.1 */
/* Copyright © 2026      GSI Helmholtzzentrum fuer Schwerionenforschung GmbH
 *                       Matthias Kretz <m.kretz@gsi.de>
 */

#define VIR_EXTENSIONS 1
#include "support.h"

namespace std
{
  constexpr float
  roundeven(float x)
  { return __builtin_roundevenf(x); }

  constexpr double
  roundeven(double x)
  { return __builtin_roundeven(x); }
}

namespace std::simd
{
  template <_TargetTraits _Traits = {}, __math_floating_point _Vp>
    [[__gnu__::__always_inline__, __gnu__::__const__]]
    inline __deduced_vec_t<_Vp>
    roundeven(const _Vp& __x)
    { _GLIBCXX_SIMD_MATH_1ARG_IMPL(roundeven); }

  template <_TargetTraits _Traits = _TargetTraits()._M_math_abi(), typename TV>
    [[gnu::flatten]]
    TV
    __sin(const TV x)
    {
#if __has_builtin(__builtin_elementwise_sin)
      return __builtin_elementwise_sin(x);
#else
      constexpr int N = __width_of<TV>;
      using T = __vec_value_type<TV>;
      if constexpr (is_same_v<T, float>)
	{
	  using V = simd::vec<T, N>;
	  using M = simd::mask<T, N>;
	  using I = __integer_from<sizeof(T)>;
	  using IV = simd::rebind_t<I, V>;
	  using UV = simd::rebind_t<_UInt<sizeof(T)>, V>;

	  const IV abs_xbits = std::bit_cast<IV>(x) & 0x7fff'ffff;

	  // |x| small enough that the polynomial's
	  // r*r underflows (spurious FE_UNDERFLOW), or non-finite. They are computed
	  // with the exact scalar std::sin; the SIMD polynomial only handles the easy
	  // lanes.
	  constexpr T small = T(1) / T(1ull << (numeric_limits<T>::digits / 2)); // 0x1p-12f

	  // only 31 bits in n_i / avoid UB in [conv.fpint]
	  constexpr T large = T(1ull << numeric_limits<I>::digits) * 2;

	  // small x: sin(x) = x (because in x + x^3, x^3 is more than 2^24 times smaller than x,
	  // resulting in x)
	  const M is_not_small = abs_xbits >= std::bit_cast<I>(small);
	  const M is_not_large = abs_xbits <= std::bit_cast<I>(large);
	  const M do_polynomial = is_not_small && is_not_large;
	  const bool is_simple = all_of(do_polynomial);

	  V xf = V(x);
	  if (!is_simple) [[unlikely]] // benchmark: branchless, predicted, or not predicted?
	    xf = simd::select(do_polynomial, xf, T(0)); // avoid spurious fp exceptions

	  // FIXME: nearbyint belows should be roundeven, but that fails to vectorize?
#if __FP_FAST_FMA // assume fp-contraction
	  // n = round(x / pi)
	  const V n = nearbyint(xf * numbers::inv_pi_v<float>);
	  const IV n_i = static_cast<IV>(n);

	  // r = x - n*pi (multi-part subtraction using FMAs)
	  static constexpr T pi_1 =  0x1.921fb6p+1f;
	  static constexpr T pi_2 = -0x1.777a5cp-24f;
	  static constexpr T pi_3 = -0x1.ee59dap-49f;
	  V r = xf - n * pi_1;
	  if (any_of(std::bit_cast<V>(abs_xbits) > 2 * numbers::pi_v<T>)) [[likely]] // benchmark:
	    // branchless, predicted, or not predicted?
	    r = r - n * pi_2 - n * pi_3;
#else
	  // benchmark: is this branch faster even with FMA contraction?
	  using I64 = __integer_from<sizeof(double)>;
	  rebind_t<double, V> xd = xf;
	  const auto n = nearbyint(xd * numbers::inv_pi_v<double>);
	  const IV n_i = static_cast<IV>( // truncation is fine
				 static_cast<rebind_t<I64, V>>(n));
	  const V r = static_cast<V>(xd - n * numbers::pi_v<double>);
#endif

	  // Polynomial (Horner): y = c3; y = c2+r2*y; y = c1+r2*y; y = c0+r2*y; y = r+r3*y
	  static constexpr T c0 = -0x1.55554ep-3f;
	  static constexpr T c1 =  0x1.110f22p-7f;
	  static constexpr T c2 = -0x1.9f7cd6p-13f;
	  static constexpr T c3 =  0x1.5e6364p-19f;
	  const V r2 = r * r;
	  const V r3 = r2 * r;
	  V y = c3;
	  y = c2 + r2 * y;
	  y = c1 + r2 * y;
	  y = c0 + r2 * y;
	  y = r + r3 * y;

	  // Sign correction:
	  //               0   pi/2  pi       2pi
	  // n_i=  -1 |  0 |  0 |  1 |  1 |  2 |  2
	  //      flip|keep|keep|flip|flip|keep|keep
	  const UV n_u = static_cast<UV>(n_i);
	  const UV sign_corr = n_u << numeric_limits<I>::digits;
	  y = std::bit_cast<V>(std::bit_cast<UV>(y) ^ sign_corr);

	  if (is_simple) [[likely]] // benchmark: predicted or not predicted?
	    return y;

	  // fix up sin(x)=x and sin(NaN)
	  y = select(!is_not_small || isnan(V(x)), V(x), y); // benchmark: should this get a branch?

	  // fix up sin(+/-inf) -> NaN
	  if (any_of(isinf(V(x)))) [[unlikely]] // must branch to avoid spurious FE_INVALID
	    {
	      constexpr T inf = numeric_limits<T>::infinity();
	      y = select(isinf(V(x)), inf - inf, y); // NaN with FE_INVALID
	    }

	  // Overwrite the remaining (large) elements that were set to 0 initially.
	  const M need_scalar = !is_not_large && isfinite(V(x));
	  TV res = y;
	  if (any_of(need_scalar)) [[unlikely]] // benchmark: branchless, predicted, or not
	    { // predicted?
	      static_assert(numeric_limits<unsigned>::digits >= __width_of<TV>);
	      const unsigned mask_bits = need_scalar.to_ullong();
	      __bit_foreach(mask_bits, [&](int i) {
		res[i] = std::sin(x[i]);
	      });
	    }

	  return res;
	}
      else
	{
	  constexpr auto [...is] = _IotaArray<N>;
	  return TV{std::sin(x[is])...};
	}
#endif
    }

  template <_TargetTraits _Traits = _TargetTraits()._M_math_abi(), typename V0, typename V1>
    [[gnu::flatten]]
    _GLIBCXX_SIMD_MATH_RET_TYPE(V0, V1)
    __2x_sin(V0 x, V1 y)
    {
      V0 lo = __sin<_Traits>(x);
      V1 hi = __sin<_Traits>(y);
      _GLIBCXX_SIMD_MATH_RETURN(lo, hi);
    }

#define FN sin
#define NO_FAST
#include "instantiate_1arg.h"
}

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
	  using float_v = simd::vec<T, N>;
	  using signed_v = simd::rebind_t<__integer_from<sizeof(T)>, float_v>;
	  using unsigned_v = simd::rebind_t<_UInt<sizeof(T)>, float_v>;

	  float_v xf = float_v(x);

	  // Hard lanes: |x| large enough that the 3-part reduction loses precision
	  // (and risks spurious FE_OVERFLOW), |x| small enough that the polynomial's
	  // r*r underflows (spurious FE_UNDERFLOW), or non-finite. They are computed
	  // with the exact scalar std::sin; the SIMD polynomial only handles the easy
	  // lanes.
	  constexpr T small = std::sqrt(numeric_limits<T>::min());

	  // only 31 bits in n_i / avoid UB in [conv.fpint]
	  constexpr T large = T(1ull << numeric_limits<__integer_from<sizeof(T)>>::digits) * 2;

	  const auto is_finite = simd::isfinite(xf);

	  // Sanitize so the reduction/polynomial never sees the hard lanes, which would
	  // otherwise raise spurious FE_OVERFLOW/FE_INVALID even though their results are
	  // discarded.
	  if (!all_of(is_finite)) [[unlikely]]
	    xf = simd::select(is_finite, xf, T(1));

	  const auto is_large = abs(xf) > large;
	  const auto is_small = abs(xf) < small;
	  const auto do_scalar = is_small || is_large;
	  if (any_of(do_scalar)) [[unlikely]]
	    xf = simd::select(do_scalar, T(0), xf); // avoid FE_UNDERFLOW and FE_OVERFLOW

#if __FP_FAST_FMA // assume fp-contraction
	  // n = round(x / pi)
	  const float_v n = roundeven(xf * numbers::inv_pi_v<float>);
	  const signed_v n_i = static_cast<signed_v>(n);

	  // r = x - n*pi (multi-part subtraction using FMAs)
	  static constexpr T pi_1 =  0x1.921fb6p+1f;
	  static constexpr T pi_2 = -0x1.777a5cp-24f;
	  static constexpr T pi_3 = -0x1.ee59dap-49f;
	  const float_v r = xf - n * pi_1 - n * pi_2 - n * pi_3;
#else
	  using I64 = __integer_from<sizeof(double)>;
	  rebind_t<double, float_v> xd = xf;
	  const auto n = roundeven(xd * numbers::inv_pi_v<double>);
	  const signed_v n_i = static_cast<signed_v>( // truncation is fine
				 static_cast<rebind_t<I64, float_v>>(n));
	  const float_v r = static_cast<float_v>(xd - n * numbers::pi_v<double>);
#endif

	  // Polynomial (Horner): y = c3; y = c2+r2*y; y = c1+r2*y; y = c0+r2*y; y = r+r3*y
	  static constexpr T c0     = -0x1.55554ep-3f;
	  static constexpr T c1     =  0x1.110f22p-7f;
	  static constexpr T c2     = -0x1.9f7cd6p-13f;
	  static constexpr T c3     =  0x1.5e6364p-19f;
	  float_v r2 = r * r;
	  float_v r3 = r2 * r;
	  float_v y = c3;
	  y = c2 + r2 * y;
	  y = c1 + r2 * y;
	  y = c0 + r2 * y;
	  y = r + r3 * y;

	  // Sign correction: octant parity XOR original input sign
	  unsigned_v x_bits = std::bit_cast<unsigned_v>(x);
	  unsigned_v sign_correction = ((unsigned_v(n_i) & 1u) << 31) ^ (x_bits & 0x80000000u);
	  float_v result = std::bit_cast<float_v>(std::bit_cast<unsigned_v>(y) ^ sign_correction);

	  // Overwrite the (rare) hard lanes with the exact scalar std::sin so that both
	  // the value and the raised FP exceptions match the reference.
	  TV res = result;
	  if (any_of(do_scalar)) [[unlikely]]
	    {
	      static_assert(numeric_limits<unsigned>::digits >= __width_of<TV>);
	      const unsigned mask_bits = (do_scalar).to_ullong();
	      // Optimization potential: Consider whether the __bit_foreach loop only runs at
	      // popcount(mask_bits) <= 2. Otherwise, use a data-parallel translation of the
	      // relevant branches in the scalar std::sin implementation.
	      __bit_foreach(mask_bits, [&](int i) {
		res[i] = std::sin(x[i]);
	      });
	    }
	  if (any_of(isinf(float_v(x)))) [[unlikely]]
	    res = select(isinf(float_v(x)),
			 numeric_limits<T>::infinity() - numeric_limits<T>::infinity(),
			 float_v(res));
	  if (any_of(isnan(float_v(x)))) [[unlikely]]
	    res = select(isnan(float_v(x)), float_v(x), float_v(res));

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

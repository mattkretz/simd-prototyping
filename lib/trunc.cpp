/* SPDX-License-Identifier: GPL-3.0-or-later WITH GCC-exception-3.1 */
/* Copyright © 2026      GSI Helmholtzzentrum fuer Schwerionenforschung GmbH
 *                       Matthias Kretz <m.kretz@gsi.de>
 */

#define VIR_EXTENSIONS 1
#include "support.h"

#if _GLIBCXX_X86 && !__SSE4_1__
namespace std::simd
{
  template <_TargetTraits _Traits = _TargetTraits()._M_math_abi(), typename TV>
    [[gnu::flatten]]
    TV
    __trunc(TV __x)
    {
      using _Tp = __vec_value_type<TV>;
      using _Ip = __integer_from<sizeof(_Tp)>;
      using _IV = __vec_builtin_type_bytes<_Ip, sizeof(TV)>;
      constexpr int __mant_width = numeric_limits<_Tp>::digits - 1;
      constexpr _Ip __inf_bits = __builtin_bit_cast(_Ip, numeric_limits<_Tp>::infinity());

      const _IV __xa = __builtin_bit_cast(_IV, __fabs<_Traits>(__x));
      const auto __is_zero = __xa < __builtin_bit_cast(_Ip, _Tp(1));
      const auto __needs_trunc = (__xa < __builtin_bit_cast(_Ip, _Tp(1ull << __mant_width)))
				   && ~__is_zero;

      // compute a bitmask for setting fractional mantissa bits to 0
      // e.g 1.5f requires the bitmask 0xff80'0000
      // 0xff80'0000 is int(-8388608.f) = -(2^23)
      // 2.5f requires the bitmask 0xffc0'0000
      const _IV __biased_exp = __builtin_bit_cast(_IV, __x) & __inf_bits;
      const _IV __mask
	= __vec_cast<_IV>(
	    __builtin_bit_cast(
	      TV, __needs_trunc ? ((_Ip(__mant_width - 2) << __mant_width) - __biased_exp)
				 : _Ip()));
      return __needs_trunc ? __vec_and(__x, __builtin_bit_cast(TV, __mask))
			   : (__is_zero ? __vec_and(_S_signmask<TV>, __x) // +0/-0
					: __x);
    }

  template <_TargetTraits _Traits = _TargetTraits()._M_math_abi(), typename V0, typename V1>
    [[gnu::flatten]]
    _GLIBCXX_SIMD_MATH_RET_TYPE(V0, V1)
    __2x_trunc(V0 x, V1 y)
    {
      V0 lo = __trunc<_Traits, V0>(x);
      V1 hi = __trunc<_Traits, V1>(y);
      _GLIBCXX_SIMD_MATH_RETURN(lo, hi);
    }

#define FN trunc
#define NO_FAST 1
#include "instantiate_1arg.h"
}
#endif

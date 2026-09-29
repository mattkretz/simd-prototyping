/* SPDX-License-Identifier: BSD-3-Clause */
/* Copyright © 2024–2026 GSI Helmholtzzentrum fuer Schwerionenforschung GmbH
 *                       Matthias Kretz <m.kretz@gsi.de>
 */
// requires float

#include "unittest.h"

#if VIR_PATCH_MATH
template <typename V>
  struct Tests
  {
    using T = typename V::value_type;
    using M = typename V::mask_type;

    static_assert(std::floating_point<T>);

    using L = std::numeric_limits<T>;

    static constexpr T min = L::lowest();
    static constexpr T norm_min = L::min();
    static constexpr T max = L::max();
    static constexpr T zero = 0;

    static constexpr T after_one = 1 + L::epsilon();
    static constexpr T before_one = (2 - L::epsilon()) / 2;

    ADD_TEST(sin) {
      std::tuple {(test_iota<V> + std::cw<21>) / std::cw<3>},
      [](auto& t, V x) {
	t.verify_equal_to_ulp(sin(x), V([&](int i) -> T { return std::sin(x[i]); }), std::cw<1>)
	  ("input: {}", x);
      }
    };

    static constexpr auto sin_special_values = make_math_test {
      std::array{
#if !__FINITE_MATH_ONLY__
	L::infinity(), -L::infinity(),
	L::quiet_NaN(), -L::quiet_NaN(),
#endif
#if !_GLIBCXX_FAST_MATH
	L::denorm_min(),
	L::denorm_min() * 17,
	L::denorm_min() * 0x35f1,
	norm_min / 3,
#endif
#if !__NO_SIGNED_ZEROS__
	-zero,
#endif
	zero, norm_min, 3 * norm_min, T(1), T(2), max / 5, max / 3, max / 2, max
      },
      10000000,
      [](const auto& x) { return std::sin(x); },
      default_fec_adjust
    };

  };
#endif

/* SPDX-License-Identifier: GPL-3.0-or-later */
/* Copyright © 2025–2026 GSI Helmholtzzentrum fuer Schwerionenforschung GmbH
 *                       Matthias Kretz <m.kretz@gsi.de>
 */
// requires int
// no-fast-math

#include "unittest_pch.h"

#include <climits>

template <typename V>
  struct CheckInvocable
  {
    using T = typename V::value_type;
    static constexpr bool unsigned_integer
      = any_type_of<T, unsigned char, unsigned short, unsigned int, unsigned long,
		    unsigned long long>;
    static_assert(unsigned_integer == requires(V x) { std::bit_width(x); });
    static_assert(unsigned_integer == requires(V x) { std::countl_zero(x); });
    static_assert(unsigned_integer == requires(V x) { std::countl_one(x); });
    static_assert(unsigned_integer == requires(V x) { std::countr_zero(x); });
    static_assert(unsigned_integer == requires(V x) { std::countr_one(x); });
    static_assert(unsigned_integer == requires(V x) { std::popcount(x); });
  };

MAKE_FUNC_WRAPPER(bit_width);
MAKE_FUNC_WRAPPER(countl_zero);
MAKE_FUNC_WRAPPER(countl_one);
MAKE_FUNC_WRAPPER(countr_zero);
MAKE_FUNC_WRAPPER(countr_one);
MAKE_FUNC_WRAPPER(popcount);

template <typename V>
  requires std::integral<typename V::value_type>
    && (V::size() * sizeof(typename V::value_type) <= 70 * 4) // avoid exploding RAM usage
  struct Tests<V> : CheckInvocable<V>
  {
    using T = typename V::value_type;
    using I = std::make_signed_t<T>;
    using IV = std::simd::rebind_t<I, V>;

    static constexpr T msb = T(std::make_unsigned_t<T>(1) << (sizeof(T) * CHAR_BIT - 1));

#ifndef USE_FUN_TEST
#define USE_FUN_TEST 1
#endif
    // Testing which approach is more efficient to compile
    // N /USE_FUN_TEST: g++ -ftime-report summary
    // 20/0:  TOTAL                              :  87.92         4611M
    // 20/1:  TOTAL                              :  61.47         4600M
    // 40/0:  TOTAL                              :  84.89         5457M
    // 40/1:  TOTAL                              :  84.19         5397M

#if USE_FUN_TEST
#define FUN_TEST(fun)                                                 \
  t.template verify_equal_fun(x, fun##Obj);                           \
  t.template verify_equal_fun(y, fun##Obj)
#else
    // The value-type of reference is always going to be 'int', forcing a conversion in verify_equal
    // (unless V::value_type is 'unsigned int'). That's intentional, since we thus can find
    // (hypothetical) cases of value-changing conversions in the implementation.
#define REFERENCE(x, fun) simd::rebind_t<decltype(fun(x[0])), V>([&](int i) { return fun(x[i]); })

#define FUN_TEST(fun)                                                             \
  t.verify_equal(std::fun(x), REFERENCE(x, std::fun));                            \
  t.verify_equal(std::fun(y), REFERENCE(y, std::fun))
#endif

    ADD_TEST(BitWidth, std::__unsigned_integer<T>) {
      std::tuple {test_iota<V>, msb - test_iota<V>},
      [](auto& t, const V x, const V y) { FUN_TEST(bit_width); }
    };

    ADD_TEST(CountLZero, std::__unsigned_integer<T>) {
      std::tuple {test_iota<V>, msb - test_iota<V>},
      [](auto& t, const V x, const V y) { FUN_TEST(countl_zero); }
    };

    ADD_TEST(CountLOne, std::__unsigned_integer<T>) {
      std::tuple {test_iota<V>, msb - test_iota<V>},
      [](auto& t, const V x, const V y) { FUN_TEST(countl_one); }
    };

    ADD_TEST(CountRZero, std::__unsigned_integer<T>) {
      std::tuple {test_iota<V>, msb - test_iota<V>},
      [](auto& t, const V x, const V y) { FUN_TEST(countr_zero); }
    };

    ADD_TEST(CountROne, std::__unsigned_integer<T>) {
      std::tuple {test_iota<V>, msb - test_iota<V>},
      [](auto& t, const V x, const V y) { FUN_TEST(countr_one); }
    };

    ADD_TEST(PopCount, std::__unsigned_integer<T>) {
      std::tuple {test_iota<V>, msb - test_iota<V>},
      [](auto& t, const V x, const V y) { FUN_TEST(popcount); }
    };
  };

template <typename V>
  struct Tests : CheckInvocable<V>
  {};

#include "unittest.h"

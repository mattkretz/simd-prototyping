/* SPDX-License-Identifier: GPL-3.0-or-later */
/* Copyright © 2019–2026 GSI Helmholtzzentrum fuer Schwerionenforschung GmbH
 *                       Matthias Kretz <m.kretz@gsi.de>
 */

#include "bench.h"

MAKE_VECTORMATH_OVERLOAD(sin)

template <int Special>
  struct Benchmark<Special>
  {
    static constexpr std::array info = {
#if DELTA
      "ΔLatency", "ΔThroughput",
#endif
      "Latency", "Throughput", "Sweep"};

    template <typename T>
      static constexpr bool accept = std::has_single_bit(unsigned(size_v<T>))
				       && (size_v<T> * sizeof(value_type_t<T>) >= 16 || size_v<T> == 1);

    template <bool Latency, class T>
      static auto
      do_benchmark()
      {
        T a = T() + 0x1.fe8222p-10f;
	//T b = T() + 0x1.82a4bcp-9f;
        // b = std::numeric_limits<T>::quiet_NaN();
        using ::sin;
        using std::sin;
        if constexpr (Latency)
          return time_median<200'000>([=]() mutable {
                   T r = a;
                   r = sin(vir::make_unknown(r));
                   r = sin(vir::make_unknown(r));
                   r = sin(vir::make_unknown(r));
                   r = sin(vir::make_unknown(r));
                   vir::fake_read(r);
                   a = r;
                 }) * 0.25;
        else
          return time_median<100'000>([=]() {
                   vir::fake_read(sin(vir::make_unknown(a)));
                   vir::fake_read(sin(vir::make_unknown(a)));
                   vir::fake_read(sin(vir::make_unknown(a)));
                   vir::fake_read(sin(vir::make_unknown(a)));
                   vir::fake_read(sin(vir::make_unknown(a)));
                   vir::fake_read(sin(vir::make_unknown(a)));
                   vir::fake_read(sin(vir::make_unknown(a)));
                   vir::fake_read(sin(vir::make_unknown(a)));
                 }) * 0.125;
      }

    template <class T>
      static auto
      sweep()
      {
        using TT = value_type_t<T>;
        alignas(4096) std::array<TT, 4096> inputs;
	for (auto& x : inputs)
	  x = std::normal_distribution<TT>(TT(), std::numbers::pi_v<TT> * 4)(rnd_gen);
	/*        for (int i = 0; i < 1024; ++i)
          {
            constexpr TT mid = sqrt(std::numeric_limits<TT>::max());
            inputs[i * 4 + 0] = 1/mid * (1 + i / TT(17));
            inputs[i * 4 + 1] = std::numeric_limits<TT>::epsilon() + i / TT(1023);
            inputs[i * 4 + 2] = mid * ((1024 - i) / TT(1025));
            inputs[i * 4 + 3] = mid * (i / TT(1024));
	    }*/
        // finally, sprinkle one subnormal and one huge number into the mix
	//inputs[3011] = std::numeric_limits<TT>::min() * TT(0.12);
	//inputs[3903] = std::numeric_limits<TT>::max() * TT(0.93);
        using ::sin;
        using std::sin;
        return time_median<1>([&] {
		 T acc = {};
		 for (unsigned j = 0; j < inputs.size(); j += size_v<T>)
                   {
		     T a = load<T>(inputs, j);
		     acc += sin(a);
                   }
		 vir::fake_read(acc);
	       }) / (inputs.size() / size_v<T>);
      }

    template <class T>
      //[[gnu::flatten]]
      static Times<info.size()>
      run()
      {
#if DELTA
        T zero = T();
        vir::fake_modify(zero);
        auto process_one = [=] [[gnu::always_inline]] (auto fake, auto in) {
          T a = in[0];
          if constexpr (fake)
            {
              vir::fake_read(a);
              a -= zero;
            }
          else
            {
              using ::sin;
              using std::sin;
              T r = sin(a);
              a -= r;
            }
          return std::array {a};
        };

        std::array<T, 1> data[8] = {};
        for (auto& d : data)
          {
            d[0] += 0x1.fe8222p-10f;
	    //d[1] += 0x1.82a4bcp-9f;
          }
#endif
        return {
#if DELTA
          time_latency(data, process_one),
          time_throughput(data, process_one),
#endif
          do_benchmark<true, T>(),
          do_benchmark<false, T>(),
          sweep<T>()
        };
      }
  };

void
bench_main()
{
  std::cout << "Latency: x = sin(x) in a long loop.\n"
	    << "Throughput: many sin(a) calls for the same input.\n"
	    << "Sweep: accumulate sin(x) where x is out of 4096 normal "
	       "distributed values (0 ± 4pi).\n";
  bench_all<float>();
  //bench_all<double>();
}

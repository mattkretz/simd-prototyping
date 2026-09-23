# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright © 2025–2026 GSI Helmholtzzentrum fuer Schwerionenforschung GmbH
#                       Matthias Kretz <m.kretz@gsi.de>

info:
	@echo "Build"
	@echo "====="
	@echo "> ./make.py all"
	@echo
	@echo "Installation"
	@echo "============"
	@echo "> make prefix=~/.local install"
	@echo
	@echo "Alternatively, install into the compiler's standard library directory:"
	@echo "> make install-system"
	@echo
	@echo "To uninstall from the system:"
	@echo "> make uninstall-system"
	@echo
	@echo "Testing"
	@echo "======="
	@echo "Compile and run tests via './make.py check'."
	@echo "For all possible check targets call './make.py help'."

prefix = /usr
includedir = $(prefix)/include

install:
	@echo "Installing to $(prefix)/include"
	install -d $(includedir)/bits
	install -m 644 -t $(includedir) simd
	install -m 644 -t $(includedir)/bits bits/*.h

deploy:
	./deploy.sh

sysincludedir = $(dir $(shell echo "#include <vector>"|"$(CXX)" -std=c++17 -x c++ -E -o- -|grep '^# 1 "/.*/vector"'|cut -d'"' -f2))

install-system:
	@echo "Installing to $(sysincludedir)"
	@result=0; for i in bits/*.h; do \
		test -f $(sysincludedir)$$i || continue; \
		echo "Error: would overwrite $$i"; \
		result=1; \
	done; exit $$result
	install -m 644 -t $(sysincludedir) simd
	install -m 644 -t $(sysincludedir)/bits bits/*.h

uninstall-system:
	@echo "Uninstalling from $(sysincludedir)"
	@rm $(sysincludedir)simd
	@for i in bits/*.h; do rm $(sysincludedir)$$i; done

checkpoint:
	@if [ -z "$(filename)" ]; \
		then echo "ERROR: Pass 'filename=<path to tarball>' to 'make checkpoint'.";\
		exit 1;\
	fi
	@tar -cz -f $(filename) check/* obj/*.hpp obj/*.depend

.PHONY: metrics
metrics:
	@sloccount *.h tests/*.h Makefile*

.PHONY: clean
clean:
	rm -rf check/*
	rm -rf obj/*
	rm -r check obj

################################################
### TODO: move the following over to make.py ###
################################################

REPORTFLAGS=-fmem-report -ftime-report # -Q

.PHONY: FORCE
$(objdir)/%.report: FORCE
	@mkdir -p $(dir $@)
	@echo "Build time reports for $*" | tee -a $@
	@echo "$(LINK_CXX) $(CXXFLAGS) $(REPORTFLAGS)" >> $@
	@schedtool -F -p 10 -a 0xf -e $(LINK_CXX) $(CXXFLAGS) $(REPORTFLAGS) -march=$(call getarch,$*) \
		-D UNITTEST_TYPE="$(call gettype,$*)" \
		-D UNITTEST_WIDTH=$(call getwidth,$*) \
		-c -o $(objdir)/$*.o tests/$(call gettest,$*).cpp 2>&1 | tee -a $@
	@echo "Build time reports for $* done"

$(objdir)/%.perf.data: FORCE
	@mkdir -p $(dir $@)
	@echo "Run perf record on GCC for $*" | tee -a $@
	@echo "$(LINK_CXX) $(CXXFLAGS)" >> $@
	@perf record --call-graph fp -o $@ -- $(LINK_CXX) $(CXXFLAGS) -march=$(call getarch,$*) \
		-D UNITTEST_TYPE="$(call gettype,$*)" \
		-D UNITTEST_WIDTH=$(call getwidth,$*) \
		-c -o $(objdir)/$*.o tests/$(call gettest,$*).cpp

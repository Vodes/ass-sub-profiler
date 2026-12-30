// CPython generates this file while it is being configured. Extensions that only
// use the stable ABI need little more than the type sizes, which are the same on
// every 64-bit Linux and macOS target. Windows uses the one from CPython.

#ifndef Py_PYCONFIG_H
#define Py_PYCONFIG_H

#if !defined(__LP64__)
#error "only 64-bit targets are supported"
#endif

// nanobind expects Python.h to include this, but the stable ABI variant doesn't.
#include <stdio.h>

#define SIZEOF_INT 4
#define SIZEOF_LONG 8
#define SIZEOF_LONG_LONG 8
#define SIZEOF_VOID_P 8
#define SIZEOF_SIZE_T 8
#define SIZEOF_UINTPTR_T 8
#define SIZEOF_TIME_T 8
#define SIZEOF_PID_T 4
#define SIZEOF_PTHREAD_T 8
#define SIZEOF_WCHAR_T 4
#define SIZEOF__BOOL 1

#define HAVE_LONG_LONG 1
#define HAVE_SSIZE_T 1
#define HAVE_STDDEF_H 1
#define HAVE_SYS_SELECT_H 1
#define HAVE_SYS_STAT_H 1
#define HAVE_SYS_TIME_H 1
#define HAVE_WCHAR_H 1

#define WITH_THREAD 1

#endif

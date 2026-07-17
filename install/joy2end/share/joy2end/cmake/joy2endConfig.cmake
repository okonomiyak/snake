# generated from ament/cmake/core/templates/nameConfig.cmake.in

# prevent multiple inclusion
if(_joy2end_CONFIG_INCLUDED)
  # ensure to keep the found flag the same
  if(NOT DEFINED joy2end_FOUND)
    # explicitly set it to FALSE, otherwise CMake will set it to TRUE
    set(joy2end_FOUND FALSE)
  elseif(NOT joy2end_FOUND)
    # use separate condition to avoid uninitialized variable warning
    set(joy2end_FOUND FALSE)
  endif()
  return()
endif()
set(_joy2end_CONFIG_INCLUDED TRUE)

# output package information
if(NOT joy2end_FIND_QUIETLY)
  message(STATUS "Found joy2end: 0.0.0 (${joy2end_DIR})")
endif()

# warn when using a deprecated package
if(NOT "" STREQUAL "")
  set(_msg "Package 'joy2end' is deprecated")
  # append custom deprecation text if available
  if(NOT "" STREQUAL "TRUE")
    set(_msg "${_msg} ()")
  endif()
  # optionally quiet the deprecation message
  if(NOT joy2end_DEPRECATED_QUIET)
    message(DEPRECATION "${_msg}")
  endif()
endif()

# flag package as ament-based to distinguish it after being find_package()-ed
set(joy2end_FOUND_AMENT_PACKAGE TRUE)

# include all config extra files
set(_extras "")
foreach(_extra ${_extras})
  include("${joy2end_DIR}/${_extra}")
endforeach()

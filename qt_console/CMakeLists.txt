cmake_minimum_required(VERSION 3.16)
project(product_test_console VERSION 0.1 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)

option(PT_WITH_BMCV "Build the optional BMCV/DRM zero-copy video path" OFF)
set(BMCV_INCLUDE_DIR "" CACHE PATH "libsophon/bmcv include directory")
set(BMCV_LIB_DIR "" CACHE PATH "libsophon/bmcv library directory")
set(FFMPEG_INCLUDE_DIR "" CACHE PATH "sophon-ffmpeg include directory")
set(FFMPEG_LIB_DIR "" CACHE PATH "sophon-ffmpeg library directory")

find_package(Qt5 5.12 REQUIRED COMPONENTS Widgets Network)
find_package(PkgConfig REQUIRED)
pkg_check_modules(LIBDRM REQUIRED libdrm)

add_executable(product-test-console
    main.cpp
    api_client.cpp
    main_window.cpp
    drm_video.cpp
    video/bmcv_video_source.cpp
)

target_include_directories(product-test-console PRIVATE
    ${LIBDRM_INCLUDE_DIRS}
)

target_link_libraries(product-test-console PRIVATE
    Qt5::Widgets
    Qt5::Network
    ${LIBDRM_LIBRARIES}
)

if(PT_WITH_BMCV)
    if(NOT BMCV_INCLUDE_DIR OR NOT BMCV_LIB_DIR)
        message(FATAL_ERROR "PT_WITH_BMCV=ON requires BMCV_INCLUDE_DIR and BMCV_LIB_DIR")
    endif()
    target_sources(product-test-console PRIVATE
        video/drm_bmcv_presenter.cpp
    )
    target_compile_definitions(product-test-console PRIVATE PT_WITH_BMCV=1)
    target_include_directories(product-test-console PRIVATE
        ${BMCV_INCLUDE_DIR}
        ${FFMPEG_INCLUDE_DIR}
    )
    target_link_directories(product-test-console PRIVATE
        ${BMCV_LIB_DIR}
        ${FFMPEG_LIB_DIR}
    )
    target_link_libraries(product-test-console PRIVATE
        bmcv bmlib bmrt
        avformat avcodec avutil swscale
        pthread
    )
endif()

install(TARGETS product-test-console RUNTIME DESTINATION bin)

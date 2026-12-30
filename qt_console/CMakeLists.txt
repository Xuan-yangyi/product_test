cmake_minimum_required(VERSION 3.16)
project(product_test_console VERSION 0.2 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)

option(PT_WITH_BMCV "Build the optional BMCV/DRM zero-copy video path" OFF)
option(PT_BUILD_TESTS "Build the Qt unit tests" OFF)
set(BMCV_INCLUDE_DIR "" CACHE PATH "libsophon/bmcv include directory")
set(BMCV_LIB_DIR "" CACHE PATH "libsophon/bmcv library directory")
set(FFMPEG_INCLUDE_DIR "" CACHE PATH "sophon-ffmpeg include directory")
set(FFMPEG_LIB_DIR "" CACHE PATH "sophon-ffmpeg library directory")

find_package(Qt5 5.12 REQUIRED COMPONENTS Widgets Network)
find_package(PkgConfig REQUIRED)
pkg_check_modules(LIBDRM REQUIRED libdrm)
pkg_check_modules(QTERMWIDGET5 REQUIRED IMPORTED_TARGET qtermwidget5)

add_executable(product-test-console
    main.cpp
    api_client.cpp
    main_window.cpp
    drm_video.cpp
    ui/theme.cpp
    ui/widgets.cpp
    ui/crash_guard.cpp
    ui/serial_monitor_dialog.cpp
    ui/nav_menu.cpp
    ui/status_bar.cpp
    ui/product_line.cpp
    ui/image_decode.cpp
    ui/network_info.cpp
    ui/dialogs.cpp
    ui/shell_audit.cpp
    ui/platform_shell_dialog.cpp
    ui/charts.cpp
    pages/page_widget.cpp
    pages/production_page.cpp
    pages/interface_page.cpp
    pages/aging_page.cpp
    pages/results_page.cpp
    pages/result_detail_page.cpp
    pages/oem_page.cpp
    pages/sn_capture_page.cpp
    pages/idh_page.cpp
    pages/config_page.cpp
    pages/camera_page.cpp
    pages/device_page.cpp
    pages/product_model_page.cpp
    pages/ai_report_page.cpp
    pages/firmware_page.cpp
    pages/firmware_prepare_dialog.cpp
    video/bmcv_video_source.cpp
)

target_include_directories(product-test-console PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}
    ${LIBDRM_INCLUDE_DIRS}
)

target_link_libraries(product-test-console PRIVATE
    Qt5::Widgets
    Qt5::Network
    PkgConfig::QTERMWIDGET5
    util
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
        avformat avcodec avutil avfilter swscale
        pthread
    )
endif()

if(PT_BUILD_TESTS)
    enable_testing()
    find_package(Qt5 5.12 REQUIRED COMPONENTS Test)
    add_subdirectory(tests)
endif()

install(TARGETS product-test-console RUNTIME DESTINATION bin)

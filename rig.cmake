# LMS Rig — included from ysfx's cmake.plugin.txt when LMS_RIG_DIR is set.
#   cmake -B build -DLMS_RIG_DIR=$HOME/lms-rig -DYSFX_PORTABLE=ON && cmake --build build --target lms_rig_Standalone
# -DYSFX_PORTABLE=ON is the build that ships: the JSFX translated to C++ and
# compiled in (below), no JIT. Without it EEL2's JIT compiles them as they load.

# (Windows hands it over with backslashes, which CMake reads as escapes.)
file(TO_CMAKE_PATH "${LMS_RIG_DIR}" LMS_RIG_DIR)

juce_add_plugin(lms_rig
    PLUGIN_CODE "Lrig"
    PLUGIN_MANUFACTURER_CODE "LMSx"
    PRODUCT_NAME "LMS Rig"
    COMPANY_NAME "LMS"
    BUNDLE_ID "com.lms.rig"
    FORMATS Standalone VST3
    NEEDS_MIDI_INPUT FALSE
    NEEDS_MIDI_OUTPUT FALSE
    NEEDS_CURL FALSE
    NEEDS_WEB_BROWSER FALSE
    IS_SYNTH FALSE
    COPY_PLUGIN_AFTER_BUILD FALSE)

# the JSFX themselves ship inside the app; extracted to the user's app-data dir on launch
file(GLOB LMS_RIG_JSFX
    "${LMS_RIG_DIR}/jsfx/lms_*_v2.jsfx"
    "${LMS_RIG_DIR}/jsfx/lms_satans_pedalboard.jsfx"
    "${LMS_RIG_DIR}/jsfx/lms_rtw.jsfx"
    "${LMS_RIG_DIR}/jsfx/lms_mega_increasinator.jsfx"
    "${LMS_RIG_DIR}/jsfx/lms_core.jsfx-inc"
    "${LMS_RIG_DIR}/jsfx/shakebot_logo.png")
juce_add_binary_data(lms_rig_jsfx NAMESPACE LmsRigData SOURCES ${LMS_RIG_JSFX})
set_target_properties(lms_rig_jsfx PROPERTIES POSITION_INDEPENDENT_CODE ON)

file(GLOB LMS_RIG_YSFX_SOURCES
    "${PROJECT_SOURCE_DIR}/plugin/*.cpp"
    "${PROJECT_SOURCE_DIR}/plugin/components/*.cpp"
    "${PROJECT_SOURCE_DIR}/plugin/utility/*.cpp")

target_sources(lms_rig
    PRIVATE
        ${LMS_RIG_YSFX_SOURCES}
        "${LMS_RIG_DIR}/rig.cpp"
        "${LMS_RIG_DIR}/surface.cpp"
        "${LMS_RIG_DIR}/rig.h"
        "${LMS_RIG_DIR}/rig_ui.cpp"
        "${LMS_RIG_DIR}/rig_ui.h")

target_compile_definitions(lms_rig
    PUBLIC
        VERSION_STRING="${PROJECT_VERSION}"
        "YSFX_NO_PLUGIN_ENTRY=1"
        "JUCE_WEB_BROWSER=0"
        "JUCE_USE_CURL=0"
        "JUCE_VST3_CAN_REPLACE_VST2=0")

if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
    target_compile_definitions(lms_rig PUBLIC "JUCE_JACK=1")
endif()

# Without the EEL2 JIT (-DYSFX_PORTABLE=ON: the build that ships, and the only
# one iOS allows) the JSFX are translated to C++ here and linked in: aot/jsfx_dump writes out the bytecode
# each one compiles to, aot/jsfx_gen.py turns that into a source file. The
# interpreter is some five times slower than the JIT, the translation faster
# than both.
#
# jsfx_dump runs on the build machine. When cross-compiling, generate on the
# host first (target lms_rig_aot) and pass its directory as LMS_RIG_AOT_DIR.
if(YSFX_PORTABLE)
    set(LMS_RIG_AOT_DIR "${CMAKE_CURRENT_BINARY_DIR}/lms_rig_aot" CACHE PATH "Translated JSFX sources")
    if(NOT CMAKE_CROSSCOMPILING)
        find_package(Python3 COMPONENTS Interpreter REQUIRED)
        add_executable(jsfx_dump "${LMS_RIG_DIR}/aot/jsfx_dump.cpp")
        target_link_libraries(jsfx_dump PRIVATE ysfx::ysfx)
    endif()
    set(LMS_RIG_AOT_SOURCES)
    set(LMS_RIG_AOT_DECLS "")
    set(LMS_RIG_AOT_CALLS "")
    foreach(jsfx IN LISTS LMS_RIG_JSFX)
        if(jsfx MATCHES "\\.jsfx$")
            get_filename_component(name "${jsfx}" NAME_WE)
            list(APPEND LMS_RIG_AOT_SOURCES "${LMS_RIG_AOT_DIR}/${name}.cpp")
            string(APPEND LMS_RIG_AOT_DECLS "extern const ysfx_aot_module_t jsfx_aot_${name};\n")
            string(APPEND LMS_RIG_AOT_CALLS "    ysfx_aot_register(&jsfx_aot_${name});\n")
            if(NOT CMAKE_CROSSCOMPILING)
                add_custom_command(
                    OUTPUT "${LMS_RIG_AOT_DIR}/${name}.cpp"
                    COMMAND jsfx_dump "${jsfx}" "${LMS_RIG_AOT_DIR}/${name}.ir"
                    COMMAND Python3::Interpreter "${LMS_RIG_DIR}/aot/jsfx_gen.py" "${LMS_RIG_AOT_DIR}/${name}.ir" "${LMS_RIG_AOT_DIR}/${name}.cpp"
                    DEPENDS jsfx_dump "${jsfx}" "${LMS_RIG_DIR}/jsfx/lms_core.jsfx-inc" "${LMS_RIG_DIR}/aot/jsfx_gen.py"
                    VERBATIM)
            endif()
        endif()
    endforeach()
    file(MAKE_DIRECTORY "${LMS_RIG_AOT_DIR}")
    file(WRITE "${CMAKE_CURRENT_BINARY_DIR}/lms_rig_aot_register.cpp"
        "#include \"ysfx_aot.h\"\n${LMS_RIG_AOT_DECLS}void lms_rig_aot_register()\n{\n${LMS_RIG_AOT_CALLS}}\n")

    if(NOT CMAKE_CROSSCOMPILING)
        add_custom_target(lms_rig_aot DEPENDS ${LMS_RIG_AOT_SOURCES})
    endif()

    add_library(lms_rig_aot_code OBJECT ${LMS_RIG_AOT_SOURCES} "${CMAKE_CURRENT_BINARY_DIR}/lms_rig_aot_register.cpp")
    set_target_properties(lms_rig_aot_code PROPERTIES POSITION_INDEPENDENT_CODE ON CXX_STANDARD 17)
    target_include_directories(lms_rig_aot_code PRIVATE "${LMS_RIG_DIR}/aot" "${PROJECT_SOURCE_DIR}/include" "${PROJECT_SOURCE_DIR}/thirdparty/WDL/source")
    target_compile_definitions(lms_rig_aot_code PRIVATE "EEL_TARGET_PORTABLE")
    if(NOT MSVC)
        # the same arithmetic as the interpreter, to the bit
        target_compile_options(lms_rig_aot_code PRIVATE "-ffp-contract=off")
    endif()
    target_link_libraries(lms_rig PRIVATE lms_rig_aot_code)
    target_compile_definitions(lms_rig PUBLIC "LMS_RIG_AOT=1")
endif()

# jsfx_check runs the JSFX without a window and prints a hash of what each puts
# out: the same from the JIT and from the translation, and (with the
# translation) an error if a JSFX is not running it. No JUCE in it.
if(NOT CMAKE_CROSSCOMPILING)
    add_executable(jsfx_check "${LMS_RIG_DIR}/aot/jsfx_check.cpp")
    target_link_libraries(jsfx_check PRIVATE ysfx::ysfx)
    set_target_properties(jsfx_check PROPERTIES CXX_STANDARD 17)
    if(YSFX_PORTABLE)
        target_link_libraries(jsfx_check PRIVATE lms_rig_aot_code)
        target_compile_definitions(jsfx_check PRIVATE "LMS_RIG_AOT=1")
    endif()
endif()

target_include_directories(lms_rig
    PRIVATE
        "${PROJECT_SOURCE_DIR}/plugin"
        "${LMS_RIG_DIR}")

target_link_libraries(lms_rig
    PRIVATE
        ysfx::ysfx
        json
        lms_rig_jsfx
        juce::juce_audio_processors
        juce::juce_audio_formats
        juce::juce_audio_utils
        juce::juce_audio_devices
        juce::juce_gui_basics
        juce::juce_gui_extra
        juce::juce_opengl
        juce::juce_recommended_config_flags
        juce::juce_recommended_warning_flags)

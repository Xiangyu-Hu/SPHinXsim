set(CMAKE_MODULE_PATH ${CMAKE_MODULE_PATH} ${CMAKE_SOURCE_DIR}/cmake) # main (top) cmake dir

set(CMAKE_VERBOSE_MAKEFILE on)

STRING(REGEX REPLACE ".*/(.*)" "\\1" CURRENT_FOLDER ${CMAKE_CURRENT_SOURCE_DIR})
PROJECT("${CURRENT_FOLDER}")

SET(LIBRARY_OUTPUT_PATH ${PROJECT_BINARY_DIR}/lib)
SET(EXECUTABLE_OUTPUT_PATH "${PROJECT_BINARY_DIR}/bin/")
SET(BUILD_CASES_PATH "${EXECUTABLE_OUTPUT_PATH}")
SET(BUILD_RELOAD_PATH "${EXECUTABLE_OUTPUT_PATH}/reload")

# Remove stale case folders from previous configurations before copying current test data.
foreach(CASE_CONFIG ${CMAKE_CURRENT_SOURCE_DIR}/cases/*/config.json)
    get_filename_component(CASE_DIR ${CASE_CONFIG} DIRECTORY)
    get_filename_component(CASE_NAME ${CASE_DIR} NAME)
    file(REMOVE_RECURSE ${BUILD_CASES_PATH}/${CASE_NAME})
endforeach()
file(COPY ${CMAKE_CURRENT_SOURCE_DIR}/cases/ DESTINATION ${BUILD_CASES_PATH})

if(SPHINXSIM_BUILD_PROJECT)
    if(EXISTS "${CMAKE_SOURCE_DIR}/project/simulation/2d_cases")    
        foreach(CASE_CONFIG ${CMAKE_SOURCE_DIR}/project/simulation/2d_cases/*/config.json)
            get_filename_component(CASE_DIR ${CASE_CONFIG} DIRECTORY)
            get_filename_component(CASE_NAME ${CASE_DIR} NAME)
            file(REMOVE_RECURSE ${BUILD_CASES_PATH}/${CASE_NAME})
        endforeach()
        file(COPY ${CMAKE_SOURCE_DIR}/project/simulation/2d_cases/ DESTINATION ${BUILD_CASES_PATH})
    endif()
endif()

add_executable(${PROJECT_NAME})
aux_source_directory(. DIR_SRCS)
target_sources(${PROJECT_NAME} PRIVATE ${DIR_SRCS})
target_link_libraries(${PROJECT_NAME} PRIVATE sph_simulation_2d GTest::gtest)
set_target_properties(${PROJECT_NAME} PROPERTIES VS_DEBUGGER_WORKING_DIRECTORY "${EXECUTABLE_OUTPUT_PATH}")

include(GoogleTest)
gtest_discover_tests(${PROJECT_NAME}
    WORKING_DIRECTORY ${EXECUTABLE_OUTPUT_PATH}
    DISCOVERY_MODE PRE_TEST
    TEST_PREFIX "${PROJECT_NAME}."
    PROPERTIES LABELS "simulation_class")

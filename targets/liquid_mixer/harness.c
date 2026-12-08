/* Trace harness: reads input rows (0/1, comma separated) from stdin,
 * runs one controller step per row, and prints inputs + outputs as CSV.
 * A line "#reset" resets the controller and is echoed (several traces per run).
 *
 * Input header (fixed order):
 *   start_button,emergency_button,liquid_level_1,liquid_level_2,timer_60sec_expire,timer_120sec_expire
 */
#include <stdio.h>
#include "lm.h"

#ifdef VS_COVERAGE
void vs_cov_dump(void);        /* provided by the instrumented controller */
#define COV_DUMP() vs_cov_dump()
#else
#define COV_DUMP() ((void)0)
#endif

int main(void)
{
    char line[512];
    int a, b, c, d, e, f;

    lm_reset();
    if (!fgets(line, sizeof line, stdin)) return 0;   /* skip header */

    printf("start_button,emergency_button,liquid_level_1,liquid_level_2,"
           "timer_60sec_expire,timer_120sec_expire,"
           "valve_0,valve_1,valve_2,stirring_motor,timer_60sec_start,timer_120sec_start\n");

    while (fgets(line, sizeof line, stdin)) {
        if (line[0] == '#') {
            COV_DUMP();
            lm_reset();
            printf("#reset\n");
            continue;
        }
        if (sscanf(line, "%d,%d,%d,%d,%d,%d", &a, &b, &c, &d, &e, &f) != 6) continue;
        lm_inputs in = { a, b, c, d, e, f };
        lm_outputs out;
        lm_step(&in, &out);
        printf("%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d\n", a, b, c, d, e, f,
               out.valve_0, out.valve_1, out.valve_2, out.stirring_motor,
               out.timer_60sec_start, out.timer_120sec_start);
    }
    COV_DUMP();
    return 0;
}

/*
 * Console-based todo app.
 *
 * Commands:
 *   add <description>   Add a new task
 *   list                List all tasks
 *   delete <id>         Delete the task with the given id
 *   complete <id>       Mark the task with the given id as complete
 *   help                Show help
 *   exit / quit         Exit the program
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    int id;
    char *description;
    int completed;
} Task;

static Task *tasks = NULL;
static int task_count = 0;
static int task_capacity = 0;
static int next_id = 1;

static void die_oom(void)
{
    fprintf(stderr, "Error: out of memory\n");
    exit(EXIT_FAILURE);
}

static char *xstrdup(const char *s)
{
    char *copy = strdup(s);
    if (copy == NULL)
        die_oom();
    return copy;
}

/* Strip trailing newline / carriage return characters. */
static void strip_line_end(char *s)
{
    size_t len = strlen(s);
    while (len > 0 && (s[len - 1] == '\n' || s[len - 1] == '\r'))
        s[--len] = '\0';
}

/* Split a line into the command token and the remaining argument. */
static void split_command(char *line, char **cmd, char **arg)
{
    char *p = line;

    while (*p == ' ' || *p == '\t')
        p++;
    *cmd = p;
    while (*p != '\0' && *p != ' ' && *p != '\t')
        p++;
    if (*p != '\0') {
        *p = '\0';
        p++;
        while (*p == ' ' || *p == '\t')
            p++;
    }
    *arg = p;
}

static void add_task(const char *description)
{
    Task *t;

    if (task_count == task_capacity) {
        int new_capacity = (task_capacity > 0) ? task_capacity * 2 : 8;
        Task *tmp = realloc(tasks, (size_t)new_capacity * sizeof(Task));
        if (tmp == NULL)
            die_oom();
        tasks = tmp;
        task_capacity = new_capacity;
    }

    t = &tasks[task_count];
    t->id = next_id++;
    t->description = xstrdup(description);
    t->completed = 0;
    task_count++;
}

static int find_task(int id)
{
    int i;

    for (i = 0; i < task_count; i++) {
        if (tasks[i].id == id)
            return i;
    }
    return -1;
}

static void list_tasks(void)
{
    int i;

    if (task_count == 0) {
        printf("No tasks yet. Use 'add <description>' to add one.\n");
        return;
    }
    printf("%d task(s):\n", task_count);
    for (i = 0; i < task_count; i++) {
        printf("%d. [%s] %s\n", tasks[i].id,
               tasks[i].completed ? "x" : " ",
               tasks[i].description);
    }
}

static void delete_task(int id)
{
    int idx = find_task(id);

    if (idx < 0) {
        printf("Task %d not found.\n", id);
        return;
    }
    free(tasks[idx].description);
    memmove(&tasks[idx], &tasks[idx + 1],
            (size_t)(task_count - idx - 1) * sizeof(Task));
    task_count--;
    printf("Task %d deleted.\n", id);
}

static void complete_task(int id)
{
    int idx = find_task(id);

    if (idx < 0) {
        printf("Task %d not found.\n", id);
        return;
    }
    tasks[idx].completed = 1;
    printf("Task %d marked as complete.\n", id);
}

static void print_help(void)
{
    printf("Usage: todo <command> [args]\n");
    printf("Commands:\n");
    printf("  add <description>   Add a new task\n");
    printf("  list                List all tasks\n");
    printf("  delete <id>         Delete the task with the given id\n");
    printf("  complete <id>       Mark the task with the given id as complete\n");
    printf("  help                Show this help\n");
    printf("  exit                Exit the program\n");
}

/* Parse a task id argument; returns 1 on success. */
static int parse_task_id(const char *arg, int *id_out)
{
    char *end;
    long id;

    if (arg == NULL || *arg == '\0')
        return 0;
    id = strtol(arg, &end, 10);
    if (end == arg || *end != '\0')
        return 0;
    *id_out = (int)id;
    return 1;
}

static void free_all_tasks(void)
{
    int i;

    for (i = 0; i < task_count; i++)
        free(tasks[i].description);
    free(tasks);
    tasks = NULL;
    task_count = 0;
    task_capacity = 0;
}

int main(void)
{
    char line[1024];

    printf("Todo app. Type 'help' for commands.\n");

    while (fgets(line, sizeof(line), stdin) != NULL) {
        char *cmd;
        char *arg;

        strip_line_end(line);
        if (line[0] == '\0')
            continue;

        split_command(line, &cmd, &arg);

        if (cmd[0] == '\0')
            continue;

        if (strcmp(cmd, "add") == 0) {
            if (*arg == '\0') {
                printf("Error: 'add' requires a description.\n");
            } else {
                add_task(arg);
                printf("Task added.\n");
            }
        } else if (strcmp(cmd, "list") == 0) {
            list_tasks();
        } else if (strcmp(cmd, "delete") == 0 || strcmp(cmd, "del") == 0) {
            int id;
            if (!parse_task_id(arg, &id)) {
                printf("Error: '%s' expects a task id.\n", cmd);
            } else {
                delete_task(id);
            }
        } else if (strcmp(cmd, "complete") == 0 || strcmp(cmd, "done") == 0) {
            int id;
            if (!parse_task_id(arg, &id)) {
                printf("Error: '%s' expects a task id.\n", cmd);
            } else {
                complete_task(id);
            }
        } else if (strcmp(cmd, "help") == 0) {
            print_help();
        } else if (strcmp(cmd, "exit") == 0 || strcmp(cmd, "quit") == 0) {
            break;
        } else {
            printf("Unknown command '%s'. Type 'help' for usage.\n", cmd);
        }
    }

    free_all_tasks();
    return 0;
}

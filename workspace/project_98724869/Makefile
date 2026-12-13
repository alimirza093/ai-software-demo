CC ?= gcc
CFLAGS ?= -Wall -Wextra -std=c99 -O2

TARGET = todo

all: $(TARGET)

$(TARGET): main.c
	$(CC) $(CFLAGS) -o $(TARGET) main.c

clean:
	rm -f $(TARGET)

run: $(TARGET)
	./$(TARGET)

.PHONY: all clean run

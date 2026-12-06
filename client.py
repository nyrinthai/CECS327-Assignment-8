import json
import socket

MOISTURE = "What is the average moisture inside our kitchen fridges in the past hours, week and month?"
WATER = "What is the average water consumption per cycle across our smart dishwashers in the past hour, week and month?"
ELECTRICITY = "Which house consumed more electricity in the past 24 hours, and by how much?"
QUESTIONS = (MOISTURE, WATER, ELECTRICITY)
REJECTION = "Sorry, this query cannot be processed. Please try one of the supported queries."


def main():
    server_ip = input("Enter server IP address: ")
    try:
        server_port = int(input("Enter port number to connect to: "))
        if server_port < 1 or server_port > 65535:
            raise ValueError
    except ValueError:
        print("Invalid port number. Please enter an integer between 1 and 65535.")
        return

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
            client.connect((server_ip, server_port))
            print(f"Connected to server at {server_ip}:{server_port}")
            for question in QUESTIONS:
                print(question)

            with client.makefile("rb") as responses:
                while True:
                    message = input("Enter message to send to the server: ")
                    if message == "":
                        break
                    if message not in QUESTIONS:
                        print(REJECTION)
                        continue
                    client.sendall((message + "\n").encode())
                    response = responses.readline()
                    if not response:
                        print("The server closed the connection.")
                        break
                    print(f"Received response from server: {json.loads(response)}")
    except OSError:
        print(f"Could not communicate with the server at {server_ip}:{server_port}.")
    except EOFError:
        return


if __name__ == "__main__":
    main()

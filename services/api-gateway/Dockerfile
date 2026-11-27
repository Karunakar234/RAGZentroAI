# syntax=docker/dockerfile:1
# Build context: repository root (needs database/migrations). See docker-compose.yml.
FROM maven:3.9-eclipse-temurin-21 AS build
WORKDIR /src
COPY services/api-gateway/pom.xml ./
RUN mvn -B -q dependency:go-offline
COPY services/api-gateway/src ./src
RUN mvn -B -q -DskipTests package && cp target/api-gateway-*.jar /app.jar

FROM eclipse-temurin:21-jre
RUN useradd --system --uid 10001 --no-create-home app
WORKDIR /app
COPY --from=build /app.jar /app/app.jar
COPY database/migrations /app/migrations
ENV RAGZ_MIGRATIONS_LOCATION=filesystem:/app/migrations \
    JAVA_OPTS="-XX:MaxRAMPercentage=75"
USER app
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=3s --retries=8 \
  CMD bash -c 'exec 3<>/dev/tcp/127.0.0.1/8080 && printf "GET /actuator/health/liveness HTTP/1.0\r\n\r\n" >&3 && grep -q "200" <&3'
ENTRYPOINT ["sh", "-c", "exec java $JAVA_OPTS -jar /app/app.jar"]

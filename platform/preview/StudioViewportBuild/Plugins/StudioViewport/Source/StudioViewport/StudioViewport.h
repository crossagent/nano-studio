#pragma once
#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "StudioViewport.generated.h"

UCLASS()
class UStudioViewportLibrary : public UBlueprintFunctionLibrary
{
    GENERATED_BODY()
public:
    UFUNCTION(BlueprintCallable, Category="Studio")
    static AActor* CreatorActor();

    UFUNCTION(BlueprintCallable, Category="Studio")
    static FIntPoint FrameCreator(AActor* Actor, FVector Center, FVector Direction, float Radius, float HorizontalFov);

    UFUNCTION(BlueprintCallable, Category="Studio")
    static bool CaptureCreator(AActor* Actor, FIntPoint ExpectedSize);
};
